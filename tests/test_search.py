"""Search over slides, facts and deals, and opening a result at its exact place. All companies are invented."""

import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from vc_agent import library, search
from vc_agent.core import db, repo
from vc_agent.ingest import slides
from vc_agent.ingest.layout import from_boxes
from vc_agent.web.app import app


def deck_of(*pages):
    return SimpleNamespace(layouts=list(pages))


def page(*items):
    return from_boxes([(t, x, y, x + 0.007 * len(t), y + 0.014) for t, x, y in items], 0.56)


@pytest.fixture
def deck(scanned):
    """One more deal with a deck of two slides, each with blocks in known places."""
    con = scanned
    with con:
        cid = repo.add_company(con, "SynthRotor", sector="deeptech")
        src = repo.add_source(con, cid, "deck", "rotor.pdf", "upload", "2026-12-01")
        doc = repo.insert(
            con,
            "documents",
            {"source_id": src, "company_id": cid, "sha256": "r" * 64, "filename": "rotor.pdf", "pages_json": "[]"},
        )
        slides.save(
            con,
            doc,
            deck_of(
                page(
                    ("Order book", 0.05, 0.05),
                    ("Coast guard signed for forty rotorcraft", 0.05, 0.2),
                    ("Navy trials begin in spring", 0.6, 0.45),
                ),
                page(("Exports", 0.05, 0.05), ("Two buyers in Vietnam <b>bold</b>", 0.05, 0.3)),
            ),
        )
    return con, cid, doc


def test_result_points_at_the_block(deck):
    con, cid, doc = deck
    hit = next(h for h in search.run(con, "navy trials").hits if h.kind == "slide")
    assert (hit.company_id, hit.page, hit.document_id) == (cid, 1, doc)
    x0, y0, x1, y1 = hit.box
    assert x0 >= 0.5 and 0 <= y0 < y1 <= 1 and x0 < x1 <= 1  # the right-hand block, not the whole slide


@pytest.mark.parametrize(("typed", "word"), [("vietnm", "Vietnam"), ("uav", None), ("rotorcraf", "rotorcraft")])
def test_typing_mistakes(deck, typed, word):
    hits = [h for h in search.run(deck[0], typed).hits if h.company_id == deck[1]]
    assert bool(hits) is (word is not None)
    if word:
        assert word in search.plain(hits[0].html)


def test_deck_text_is_escaped_in_results(deck):
    found = search.run(deck[0], "vietnam").hits[0].html
    assert "<b>" not in found and "&lt;b&gt;" in found and "<mark>" in found


def test_scope_and_archive(deck):
    con, cid, _ = deck
    other = repo.find_company(con, "SynthVolt")["id"]
    assert not search.run(con, "vietnam", other).hits and search.run(con, "vietnam", cid).hits
    with con:
        con.execute("UPDATE companies SET archived=1 WHERE id=?", (cid,))
    assert not search.run(con, "vietnam").hits


@pytest.mark.parametrize(
    "q", ["", "   ", '"', "AND OR NOT", "a*b(c)", "'; DROP TABLE chunks; --", "NEAR(", "x" * 5000, "₹"]
)
def test_odd_queries_never_break(deck, q):
    search.run(deck[0], q)
    search.suggest(deck[0], q)
    assert repo.one(deck[0], "SELECT count(*) n FROM chunks")["n"] > 0


def test_filter_across_deals(deck):
    con = deck[0]
    every = search.run(con, "compare revenue")
    assert len(every.table) > 1 and "SynthRotor" in every.unknown
    middle = sorted(r.number for r in every.table)[len(every.table) // 2] * 83 / 10  # about the middle, in crore
    over, under = (
        search.run(con, f"revenue over {middle:.2f} crore"),
        search.run(con, f"revenue under {middle:.2f} crore"),
    )
    names = [{r.company for r in f.table} for f in (over, under)]
    assert not names[0] & names[1] and len(names[0] | names[1]) == len(every.table)
    assert {h.company for h in over.hits} <= names[0]


def test_reading_a_deck_again_leaves_no_old_words(deck):
    con, _, doc = deck
    with con:
        slides.save(con, doc, deck_of(page(("Fresh start", 0.05, 0.05), ("Only lighthouse work now", 0.05, 0.3))))
    assert not [h for h in search.run(con, "vietnam").hits if h.kind == "slide"] and search.run(con, "lighthouse").hits


def test_old_database_moves_its_words(tmp_path, monkeypatch):
    """A database from version 0.4 keeps its slide text and becomes searchable."""
    files = sorted((db.ROOT / "schema").glob("*.sql"))
    old = sqlite3.connect(tmp_path / "vc.db")
    for f in files[:4]:
        old.executescript(f.read_text(encoding="utf-8"))
    old.execute("PRAGMA user_version = 4")
    old.execute("INSERT INTO companies(id, legal_name, brand_name) VALUES (1, 'SynthOld', 'SynthOld')")
    old.execute("PRAGMA foreign_keys = OFF")
    old.execute(
        "INSERT INTO documents(id, source_id, company_id, sha256, filename, pages_json) VALUES (1,1,1,'x','a.pdf','[]')"
    )
    old.execute(
        "INSERT INTO slides(document_id, page, title, body_json, figures_json) VALUES (1,1,'Buyers',?,'[]')",
        (json.dumps(["Railways bought ten", "Ports bought four"]),),
    )
    old.commit()
    old.close()
    monkeypatch.setenv("VC_DATA_DIR", str(tmp_path))
    con = db.connect()
    hits = search.run(con, "railways").hits
    assert hits and hits[0].box is None and repo.one(con, "SELECT count(*) n FROM chunks")["n"] == 2
    con.close()


def test_search_in_the_browser(deck):
    con, cid, doc = deck
    con.commit()
    with TestClient(app) as web:
        text = web.get("/search", params={"q": "navy trials"}).text
        assert "SynthRotor" in text and "<mark>" in text
        assert any(
            s.get("link", "").startswith(f"/company/{cid}/slides")
            for s in web.get("/find", params={"q": "navy"}).json()
        )
        assert "&lt;script&gt;" in web.get("/search", params={"q": "<script>"}).text
        assert web.get(search.run(con, "navy trials").hits[0].link).status_code == 200
        assert (
            web.get("/search/answer", params={"q": "navy"}).status_code == 200
        )  # no model: an empty answer, not an error
    assert library.deals(con)
