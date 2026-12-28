"""The database must refuse what the rules forbid, whatever the calling code or model does."""

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

SQL = (Path(__file__).parents[1] / "schema/001_init.sql").read_text(encoding="utf-8")


@pytest.fixture
def db():
    con = sqlite3.connect(":memory:")
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SQL)
    con.execute("INSERT INTO companies(id, brand_name) VALUES (1,'SynthCo A'),(2,'SynthCo B')")
    con.execute(
        "INSERT INTO sources(id,company_id,kind,independent,title,locator) VALUES"
        "(1,1,'deck',0,'Deck','a.pdf'),(2,1,'registry',1,'Filing','f.pdf'),"
        "(3,2,'data_room',0,'B room','b.xlsx'),(4,NULL,'web',1,'Report','https://example.com')"
    )
    con.execute(
        "INSERT INTO claims(id,company_id,topic,statement,metric,value,unit,period,status)"
        " VALUES (1,1,'traction','Revenue was INR 12 crore','revenue',12,'INR_CR','FY2026','FOUNDER_CLAIM')"
    )
    return con


def refuse(con, sql, match):
    with pytest.raises(sqlite3.IntegrityError, match=match):
        con.execute(sql)


def attach(con, source, claim=1):
    con.execute(
        "INSERT INTO evidence(claim_id,source_id,relation,excerpt) VALUES (?,?,'SUPPORTS','x')",
        (claim, source),
    )


def test_deck_can_never_verify(db):
    attach(db, 1)
    refuse(db, "UPDATE claims SET status='VERIFIED' WHERE id=1", "independent")


def test_independent_source_verifies_then_freezes(db):
    attach(db, 2)
    db.execute("UPDATE claims SET status='VERIFIED' WHERE id=1")
    refuse(db, "UPDATE claims SET value=99 WHERE id=1", "frozen")


def test_founder_material_cannot_be_marked_independent(db):
    refuse(db, "INSERT INTO sources(kind,independent,title,locator) VALUES('deck',1,'x','y')", "CHECK")


def test_direct_insert_as_verified_refused(db):
    refuse(
        db,
        "INSERT INTO claims(topic,statement,status) VALUES('t','s','VERIFIED')",
        "attach evidence",
    )


def test_numbers_need_metric_unit_and_period(db):
    refuse(
        db,
        "INSERT INTO claims(topic,statement,value,status) VALUES('t','s',5,'FOUNDER_CLAIM')",
        "CHECK",
    )


def test_estimate_needs_method_and_unknown_needs_route(db):
    refuse(db, "INSERT INTO claims(topic,statement,status) VALUES('t','s','ESTIMATE')", "CHECK")
    refuse(db, "INSERT INTO claims(topic,statement,status) VALUES('t','s','UNKNOWN')", "CHECK")


def test_company_isolation(db):
    with pytest.raises(sqlite3.IntegrityError, match="cross-company"):
        attach(db, 3)
    attach(db, 4)  # public sources are fine


def test_private_source_cannot_support_public_claim(db):
    db.execute("INSERT INTO claims(id,topic,statement,status) VALUES(9,'market','m','FOUNDER_CLAIM')")
    with pytest.raises(sqlite3.IntegrityError, match="cross-company"):
        attach(db, 3, claim=9)


def test_stage_change_needs_single_use_matching_approval(db):
    db.execute("UPDATE companies SET stage='SCREENED' WHERE id=1")
    refuse(db, "UPDATE companies SET stage='PASSED' WHERE id=1", "approval")
    now = datetime.now(UTC).isoformat()
    db.execute(
        "INSERT INTO approvals(company_id,action,payload,status,decided_by,decided_at)"
        " VALUES(1,'STAGE_CHANGE','TRACKING','APPROVED','investor',?)",
        (now,),
    )
    refuse(db, "UPDATE companies SET stage='PASSED' WHERE id=1", "approval")
    db.execute("UPDATE companies SET stage='TRACKING' WHERE id=1")
    assert db.execute("SELECT status FROM approvals").fetchone()[0] == "USED"
    assert db.execute("SELECT count(*) FROM audit_log").fetchone()[0] == 2


def test_history_is_append_only(db):
    db.execute("INSERT INTO audit_log(actor,action,detail) VALUES('a','b','c')")
    refuse(db, "DELETE FROM audit_log", "append-only")
    attach(db, 2)
    refuse(db, "DELETE FROM evidence", "append-only")
    refuse(db, "UPDATE sources SET title='z' WHERE id=1", "immutable")


def test_old_metrics_are_marked_stale(db):
    for days, value in ((200, 1.0), (90, 2.0)):
        db.execute(
            "INSERT INTO portfolio_metrics(company_id,metric,value,unit,as_of,source_id)"
            " VALUES(1,'cash',?,'INR_CR',?,1)",
            (value, str(date.today() - timedelta(days=days))),
        )
    assert db.execute("SELECT value, is_stale FROM v_latest_metrics").fetchall() == [(2.0, 1)]


def test_done_step_is_not_repeated(db):
    q = "INSERT INTO runs(pipeline,step,input_hash,status) VALUES('screen','extract','h','DONE')"
    db.execute(q)
    refuse(db, q, "UNIQUE")
