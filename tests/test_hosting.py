"""A copy on a server: sign-in, allowed hosts, backups and space."""

import sqlite3
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pptx import Presentation
from typer.testing import CliRunner

from vc_agent import cli, pipelines, storage
from vc_agent.core import repo
from vc_agent.core.config import data_dir
from vc_agent.llm import gateway
from vc_agent.web import auth
from vc_agent.web.app import app

ROOT = Path(__file__).parents[1]
PASSWORD = "synthetic test phrase"  # noqa: S105


@pytest.fixture
def hosted(con, monkeypatch):
    monkeypatch.setenv("VC_PASSWORD_HASH", auth.make_hash(PASSWORD))
    monkeypatch.setenv("VC_HOSTS", "deals.example")
    auth._sessions.clear()
    auth._fails.clear()
    with TestClient(
        app, base_url="https://deals.example", headers={"accept": "text/html"}, follow_redirects=False
    ) as c:
        yield c
    auth._fails.clear()


def test_nothing_opens_before_signing_in(hosted):
    assert hosted.get("/").headers["location"] == "/login"
    assert hosted.get("/find?q=volt", headers={"accept": "application/json"}).status_code == 401
    assert hosted.post("/scan").status_code == 401
    assert hosted.get("/login").status_code == 200 and hosted.get("/health").json() == {"ok": True}


def test_sign_in_and_out(hosted):
    assert "bad=" in hosted.post("/login", data={"password": "wrong"}).headers["location"]
    r = hosted.post("/login", data={"password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert "Sign out" in hosted.get("/").text
    token = hosted.cookies[auth.COOKIE]
    hosted.post("/logout")
    assert not auth.valid(token)


def test_guessing_is_locked_out(hosted):
    for _ in range(auth.TRIES):
        hosted.post("/login", data={"password": "wrong"})
    assert "Too+many" in hosted.post("/login", data={"password": PASSWORD}).headers["location"]


def test_other_hosts_and_other_sites_are_refused(hosted, monkeypatch):
    assert hosted.get("https://evil.example/login").status_code == 403
    assert (
        hosted.post("/login", data={"password": PASSWORD}, headers={"origin": "https://evil.example"}).status_code
        == 403
    )
    monkeypatch.delenv("VC_PASSWORD_HASH")  # no password: only this computer, whatever VC_HOSTS says
    assert hosted.get("/").status_code == 403


def test_host_command_refuses_without_a_password(monkeypatch):
    monkeypatch.delenv("VC_PASSWORD_HASH", raising=False)
    got = CliRunner().invoke(cli.app, ["host"])
    assert got.exit_code == 1 and "vc password" in got.output
    with pytest.raises(ValueError, match="12"):
        auth.make_hash("short")


def test_model_form_checks_the_address(con):
    try:
        with TestClient(app) as web:
            assert "Not saved" in web.post("/settings/model", data={"url": "https://api.openai.com", "model": "m"}).text
            assert not (data_dir() / gateway.SETTINGS).exists()
            web.post("/settings/model", data={"url": "http://127.0.0.1:9", "model": "m", "key": "secret-key-1"})
            assert gateway.on() and "secret-key-1" not in web.get("/settings").text
            assert gateway.away() == ""
            gateway.save("http://10.9.9.9:1", "m", "")
            assert gateway.away() == "10.9.9.9"
            web.post("/settings/model", data={"model": ""})
            assert not gateway.on()
    finally:
        (data_dir() / gateway.SETTINGS).unlink(missing_ok=True)


def test_old_memos_are_cleared_and_backup_opens(scanned, volt, tmp_path):
    made = [pipelines.build_memo(scanned, volt) for _ in range(storage.KEEP + 2)]
    kept = [Path(m["pptx_path"]).exists() for m in made]
    assert kept == [False, False] + [True] * storage.KEEP
    original = {p.name for p in (data_dir() / "files").rglob("*")}
    storage.clean(scanned)
    assert {p.name for p in (data_dir() / "files").rglob("*")} == original and Path(made[-1]["pptx_path"]).exists()
    copy = sqlite3.connect(storage.backup(scanned, tmp_path / "b" / "copy.db"))
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert (
        copy.execute("SELECT count(*) FROM companies").fetchone()[0]
        == repo.one(scanned, "SELECT count(*) n FROM companies")["n"]
    )
    copy.close()


def test_memo_follows_the_deck_and_a_model_can_only_reword(scanned, volt):
    titles = {}
    for c in repo.rows(
        scanned, "SELECT id, brand_name FROM companies WHERE id NOT IN (SELECT company_id FROM holdings)"
    ):
        memo = pipelines.build_memo(scanned, c["id"])
        titles[c["brand_name"]] = [s.shapes.title.text for s in Presentation(memo["pptx_path"]).slides]
    assert len({len(t) for t in titles.values()}) > 1  # not one template for all
    assert all(5 <= len(t) <= 15 for t in titles.values()), titles
    memo = pipelines.build_memo(
        scanned, volt, writer=lambda name, lines: {lines[0]["key"]: {"headline": "Better words"}}
    )
    better = [s.shapes.title.text for s in Presentation(memo["pptx_path"]).slides]
    assert better[0] == "Better words" and better[1:] == titles["SynthVolt"][1:]


def test_server_files_are_safe():
    compose = yaml.safe_load((ROOT / "deploy/compose.yaml").read_text(encoding="utf-8"))
    app_, web, model = (compose["services"][k] for k in ("app", "web", "model"))
    assert "ports" not in app_ and "ports" not in model and web["ports"] == ["80:80", "443:443"]
    assert compose["networks"]["inside"]["internal"] and app_["networks"] == ["inside"]
    assert "USER vc" in (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
