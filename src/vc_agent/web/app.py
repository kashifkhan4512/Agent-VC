"""Local web app. Listens on this computer only and makes no outside requests."""

from __future__ import annotations

import json
import mimetypes
import re
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urlencode, urlparse

from fastapi import Depends, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from openpyxl import load_workbook

from .. import ask, demo, jobs, library, pipelines, report, search, storage
from ..analysis import diligence, factcheck, metrics, screen
from ..analysis.facts import INR_PER_USD, LABELS, Facts, arithmetic_checks, fmt, show
from ..core import db, repo
from ..core.config import all_facts, data_dir, demo_mode, save_rules, scoring, set_mode
from ..finance import inputs as deal_inputs
from ..finance import whatif
from ..ingest import mailbox
from ..ingest.extract import METRICS
from ..ingest.parse import MAX_BYTES, ParseError
from ..ingest.service import add_founder_figure, add_independent_evidence, correct_claim
from ..llm import gateway
from ..memo.charts import columns, spark
from ..memo.formula import FormulaError
from ..outbound import drafts
from ..portfolio import service as portfolio
from ..research import gate
from . import auth, graphs
from .glossary import GLOSSARY

HERE = Path(__file__).parent
mimetypes.add_type("text/javascript", ".js")  # some Windows set-ups register .js as plain text, which browsers refuse
mimetypes.add_type("text/css", ".css")
OPEN = ("/login", "/static/", "/health")  # the only addresses that work before signing in
LOCAL = {"127.0.0.1", "localhost", "testserver"}
app = FastAPI(title="VC agent", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
pages = Jinja2Templates(directory=HERE / "templates")
pages.env.globals |= {
    "LABELS": LABELS,
    "fmt": fmt,
    "show": show,
    "demo_mode": demo_mode,
    "NAMES": screen.NAMES,
    "today": date.today,
    "plain": lambda v, u: factcheck.plain(v, u).replace("INR ", "₹"),
    "VERDICTS": factcheck.VERDICTS,
    "GLOSSARY": GLOSSARY,
    "money": report.money,
    "headline": report.headline,
}
WORDS = {
    "TAKE_MEETING": "Take meeting",
    "TRACK": "Track",
    "PASS": "Pass",
    "FOUNDER_CLAIM": "Founder claim",
    "NEEDS_YOU": "Needs you",
    "ai": "AI",
    "IC": "Investment committee",
    "SCREENED": "New",
}
pages.env.filters["upfirst"] = lambda s: s[:1].upper() + s[1:]
pages.env.filters["words"] = lambda s: WORDS.get(s, str(s).replace("_", " ").capitalize())


SEARCHES = [
    "revenue over 10 crore",
    "compare valuation",
    "highest growth",
    "patents",
    "government customers",
    "exports",
    "who are the founders",
]
STAGES = ["SCREENED", "TRACKING", "MEETING", "DILIGENCE", "IC", "PASSED"]
AGENT_URL = "vscode://anthropic.claude-code/open?prompt=" + quote("/fact-check")
GMAIL_URL = "https://mail.google.com/mail/u/0/#search/"
GMAIL_SEARCH = 'has:attachment (pitch OR deck OR raising OR "seed round")'
# What each company tab is for, and what to open next, in plain words.
GUIDE = {
    "overview": ("", "memo", "read the memo"),
    "memo": ("The case in slides, ready to present.", "model", "try the model"),
    "model": (
        "Move the sliders to see what changes. The Excel file has every formula.",
        "factcheck",
        "check the claims",
    ),
    "factcheck": (
        "What the deck says, against outside sources and against its own numbers.",
        "diligence",
        "see the risks",
    ),
    "diligence": ("What must be true, what looks risky, and what to ask the founder.", "slides", "look at the slides"),
    "slides": ("Every slide, with the figures and words found on it.", "evidence", "see every fact"),
    "evidence": (
        "Every fact used, with the exact words it came from. A founder claim is not yet proven.",
        "screen",
        "see the score",
    ),
    "screen": ("A first look at the deck: is it worth a meeting, and why.", "challenge", "hear the case against"),
    "challenge": ("The strongest case against investing.", "overview", "go back to the report"),
    "ask": ("Answers come only from this deal's slides, facts and model.", "overview", "go back to the report"),
}


def database() -> Iterator[sqlite3.Connection]:
    con = db.connect()
    con.close()  # apply migrations once, then open a connection usable from the worker thread
    con = sqlite3.connect(str(data_dir() / "vc.db"), timeout=15, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
    finally:
        con.close()


Con = Annotated[sqlite3.Connection, Depends(database)]
Text = Annotated[str, Form()]


@app.middleware("http")
async def protect(request: Request, call_next):  # noqa: ANN001, ANN201
    """Refuse other hosts and cross-site form posts, and stop pages loading anything from outside."""
    if request.url.hostname not in LOCAL | auth.hosts():
        return PlainTextResponse("This app only answers on this computer.", 403)
    if auth.on() and not request.url.path.startswith(OPEN) and not auth.valid(request.cookies.get(auth.COOKIE)):
        if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
            return RedirectResponse("/login", 303)
        return PlainTextResponse("Please sign in.", 401)
    if request.method == "POST":
        origin = request.headers.get("origin") or request.headers.get("referer")
        if origin and (urlparse(origin).hostname, urlparse(origin).port) != (request.url.hostname, request.url.port):
            return PlainTextResponse("Blocked: the request came from another site.", 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(repo.NotFoundError)
async def missing(request: Request, exc: Exception) -> Response:
    return pages.TemplateResponse(request, "message.html", {"title": "Not found", "text": str(exc)}, status_code=404)


def go(path: str, note: str = "", bad: bool = False) -> RedirectResponse:
    return RedirectResponse(
        path + (("&" if "?" in path else "?") + urlencode({"bad" if bad else "ok": note}) if note else ""), 303
    )


def view(request: Request, name: str, **data) -> HTMLResponse:  # noqa: ANN003
    return pages.TemplateResponse(request, name, data)


def _recent() -> list[sqlite3.Row]:
    """Deals for the side bar: favourites, then the newest."""
    con = db.connect()
    try:
        return repo.rows(
            con,
            "SELECT id, brand_name, starred FROM companies WHERE archived=0 AND id NOT IN (SELECT company_id FROM holdings) "
            "AND id IN (SELECT company_id FROM screens) ORDER BY starred DESC, id DESC LIMIT 8",
        )
    finally:
        con.close()


pages.env.globals.update(recent=_recent, signed_in=auth.on, model_away=gateway.away)


# Signing in to a hosted copy --------------------------------------------------
@app.get("/health")
def health(con: Con) -> dict:
    con.execute("SELECT 1 FROM companies LIMIT 1")
    return {"ok": True}


@app.get("/login")
def login_page(request: Request) -> Response:
    if not auth.on() or auth.valid(request.cookies.get(auth.COOKIE)):
        return go("/")
    return view(request, "login.html")


@app.post("/login")
def login(request: Request, password: Text) -> Response:
    who = request.client.host if request.client else "?"
    if auth.blocked(who):
        return go("/login", "Too many wrong passwords. Wait 15 minutes.", True)
    token = auth.sign_in(password, who) if auth.on() else None
    if token is None:
        return go("/login", "That password is not right.", True)
    response = go("/")
    response.set_cookie(
        auth.COOKIE,
        token,
        max_age=auth.DAYS * 86400,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
    )
    return response


@app.post("/logout")
def logout(request: Request) -> Response:
    auth.sign_out(request.cookies.get(auth.COOKIE))
    response = go("/login")
    response.delete_cookie(auth.COOKIE)
    return response


# Search ----------------------------------------------------------------------
@app.get("/search")
def search_page(request: Request, con: Con, q: str = "", scope: Annotated[int, Query(alias="in")] = 0) -> Response:
    """One search box for everything. Inside a deal it also answers the question from that deal's facts."""
    c = repo.company(con, scope) if scope else None
    answer = ask.answer(con, scope, q) if scope and q.strip() else None
    if answer:
        answer.slides = []  # the search results below show the same places, more exactly
    return view(
        request,
        "search.html",
        q=q,
        c=c,
        a=answer,
        r=search.run(con, q, scope or None) if q.strip() else None,
        model=gateway.on(),
        pdf=None,
        tips=ask.suggestions(Facts(con, scope)) if scope else SEARCHES,
        count=repo.one(
            con,
            "SELECT count(*) AS n, count(DISTINCT company_id) AS c, count(DISTINCT document_id || '-' || page) AS s FROM chunks",
        ),
    )


@app.get("/find")
def find(con: Con, q: str = "", scope: Annotated[int, Query(alias="in")] = 0) -> JSONResponse:
    return JSONResponse(search.suggest(con, q, scope or None) if len(q.strip()) > 1 else [])


@app.get("/search/answer")
def written_answer(con: Con, q: str, scope: Annotated[int, Query(alias="in")] = 0) -> JSONResponse:
    """A short answer written by the investor's own model from the best places found. Empty when it cannot be trusted."""
    hits = search.run(con, q, scope or None, 12).hits
    lines = [f"{h.company}, {f'slide {h.page}' if h.page else h.title}: {search.plain(h.html)}" for h in hits]
    if scope:
        lines = [f"{i.title}: {i.text}" for i in ask.answer(con, scope, q).items] + lines
    links = ([""] * (len(lines) - len(hits))) + [h.link for h in hits]
    try:
        got = gateway.answer(q, lines, None) if lines and gateway.on() else None
    except gateway.ModelUnavailableError as exc:
        return JSONResponse({"problem": str(exc)})
    if got is None:
        return JSONResponse({"problem": "Your model found no answer it could support. The places below may help."})
    text, used = got
    return JSONResponse({"text": text, "sources": [{"title": lines[i - 1][:110], "link": links[i - 1]} for i in used]})


# Pipeline and inbox --------------------------------------------------------
@app.get("/")
def home(request: Request, con: Con, archived: int = 0) -> Response:
    waiting = (
        len(list(pipelines.inbox_dir().glob("*.eml")))
        - (repo.one(con, "SELECT count(*) AS n FROM inbox_items") or {"n": 0})["n"]
    )
    rows = library.deals(con, bool(archived))
    hidden = repo.one(con, "SELECT count(*) AS n FROM companies WHERE archived=1")
    return view(
        request,
        "pipeline.html",
        rows=rows,
        waiting=max(0, waiting),
        archived=archived,
        hidden=hidden["n"] if hidden else 0,
        sectors=sorted({d.row["sector"] for d in rows if d.row["sector"]}),
        stages=STAGES,
    )


@app.get("/export.xlsx")
def export(con: Con) -> Response:
    return Response(
        library.export(con),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="deals-{date.today().isoformat()}.xlsx"'},
    )


@app.get("/compare")
def compare(request: Request, con: Con, c: Annotated[list[int] | None, Query()] = None) -> Response:
    picked = [library.deal(con, i) for i in dict.fromkeys((c or [])[:5])]
    return view(request, "compare.html", picked=picked, topics=library.COMPARE, everyone=library.deals(con))


@app.get("/doc/{did}/page/{number}.jpg")
def slide_image(con: Con, did: int, number: int, w: int = 480) -> Response:
    path = library.slide(con, did, number, 1400 if w > 700 else 480, data_dir())
    if path is None:
        raise repo.NotFoundError("no picture of this page")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/doc/{did}/file")
def original(con: Con, did: int) -> Response:
    d = repo.one(
        con, "SELECT d.filename, s.locator FROM documents d JOIN sources s ON s.id=d.source_id WHERE d.id=?", (did,)
    )
    if d is None or not Path(d["locator"]).exists():
        raise repo.NotFoundError("the original file is no longer there")
    return FileResponse(d["locator"], filename=d["filename"])


@app.get("/reading/{job}")
def reading(request: Request, job: str) -> Response:
    j = jobs.get(job)
    if j is None:
        return go("/", "That reading job is finished.")
    return view(request, "reading.html", job=j)


@app.get("/reading/{job}/state")
def reading_state(job: str) -> dict:
    j = jobs.get(job)
    return {"finished": j is None or j.finished, "items": [vars(i) for i in j.items] if j else []}


# Adding emails and decks ----------------------------------------------------
@app.exception_handler(mailbox.ParseError)
async def unreadable(request: Request, exc: Exception) -> Response:
    return pages.TemplateResponse(
        request, "message.html", {"title": "Please try again", "text": str(exc), "again": True}, status_code=400
    )


@app.get("/add")
def add_page(request: Request, con: Con) -> Response:
    read = repo.one(con, "SELECT count(*) AS n FROM inbox_items")
    return view(request, "add.html", read=read["n"] if read else 0)


@app.post("/add")
def add_files(con: Con, files: Annotated[list[UploadFile], File()]) -> Response:
    """One door for everything: mailboxes and emails go to a choosing page, decks are screened at once."""
    mail = [f for f in files if Path(f.filename or "").suffix.lower() in mailbox.MAIL_TYPES]
    decks = [(Path(f.filename or "file").name, f.file.read(MAX_BYTES + 1)) for f in files if f not in mail]
    if decks and not mail:
        return RedirectResponse(f"/reading/{jobs.read_decks(decks).id}", 303)
    if decks:
        jobs.read_decks(decks)
    note, problems = (f"{len(decks)} decks are being read in the background. " if decks else ""), []
    if mail:
        try:
            staged = pipelines.stage_mail(con, [(f.filename or "", f.file) for f in mail])
            return go(f"/add/{staged.token}", note + " ".join(problems), bool(problems))
        except ParseError as exc:
            problems.append(str(exc))
    return go("/add", (note + " ".join(problems)) or "Choose a file first.", True)


@app.post("/add/sample")
def add_sample(con: Con) -> Response:
    if not demo_mode():
        return go("/add", "The sample mailbox is only available in the demo.", True)
    with (demo.SAMPLES / "sample-mailbox.mbox").open("rb") as f:
        return go(f"/add/{pipelines.stage_mail(con, [('sample.mbox', f)]).token}")


@app.get("/add/{token}")
def choose(request: Request, token: str) -> Response:
    return view(request, "choose.html", s=mailbox.load(token), shown=500)


@app.post("/add/{token}")
def import_chosen(con: Con, token: str, pick: Annotated[list[int] | None, Form()] = None) -> Response:
    if not pick:
        return go(f"/add/{token}", "Tick at least one email first.", True)
    pipelines.import_mail(con, token, set(pick))
    return go(f"/add/{token}/done")


@app.post("/add/{token}/cancel")
def cancel_import(token: str) -> Response:
    mailbox.finish(token)
    return go("/add", "The mailbox was deleted from this app. Your emails in Gmail are not affected.")


@app.get("/add/{token}/done")
def import_done(request: Request, con: Con, token: str) -> Response:
    return view(request, "done.html", r=mailbox.result(token), found={r["id"]: r for r in pipelines.pipeline(con)})


@app.get("/help")
def help_page(request: Request) -> Response:
    return view(request, "help.html")


@app.get("/help/gmail")
def gmail_help(request: Request) -> Response:
    return view(request, "gmail.html", search=GMAIL_SEARCH, search_url=GMAIL_URL + quote(GMAIL_SEARCH, safe=""))


@app.post("/workspace")
def workspace(mode: Text) -> Response:
    """Move between the invented demo and the investor's own data. The two are kept in separate folders."""
    if mode not in {"live", "demo"}:
        return go("/", "Unknown workspace.", True)
    set_mode(mode == "live")
    if mode == "demo" and not (data_dir() / "vc.db").exists():
        demo.reset()
    return go("/", "This is your own workspace." if mode == "live" else "You are back in the demo.")


@app.get("/inbox")
def inbox(request: Request, con: Con) -> Response:
    items = repo.rows(
        con,
        "SELECT i.*, c.brand_name FROM inbox_items i LEFT JOIN companies c ON c.id=i.company_id ORDER BY received DESC, i.id DESC",
    )
    return view(request, "inbox.html", items=items, folder=str(pipelines.inbox_dir()))


@app.post("/scan")
def scan(con: Con) -> Response:
    r = pipelines.scan_inbox(con)
    if not r.new:
        return go(
            "/", "No new email. " + (f"{r.skipped} already processed." if r.skipped else "The inbox folder is empty.")
        )
    return go(
        "/",
        f"{r.new} emails read, {len(r.screened)} companies screened."
        + (f" Needs you: {'; '.join(r.problems)}." if r.problems else ""),
    )


@app.post("/upload")
def upload(
    con: Con, file: Annotated[UploadFile, File()], company_id: Annotated[int | None, Form()] = None, kind: Text = "deck"
) -> Response:
    back = f"/company/{company_id}/evidence" if company_id else "/"
    if kind not in {"deck", "data_room", "founder_email"}:
        return go(back, "Unknown document type.", True)
    data = file.file.read(MAX_BYTES + 1)
    try:
        result, _ = pipelines.screen_file(con, file.filename or "file", data, company_id, kind)
    except ParseError as exc:
        return go(back, str(exc), True)
    note = f"{result.claim_count} facts read." if not result.already_seen else "This exact file was already processed."
    return go(f"/company/{result.company_id}/" + ("evidence" if company_id else "overview"), note)


@app.post("/command")
def command(con: Con, text: Text) -> Response:
    """The six commands from the brief, typed in plain words."""
    said = text.strip().strip('"')
    low = said.lower()
    if low.startswith("scan"):
        return scan(con)
    if low.startswith("portfolio"):
        return go("/portfolio")
    for words, tab in (
        ("screen", "screen"),
        ("diligence", "diligence"),
        ("build memo", "memo"),
        ("memo", "memo"),
        ("challenge", "challenge"),
    ):
        if low.startswith(words):
            name = re.sub(r"^(this deal|deck)\b", "", said[len(words) :].strip(" :[]"), flags=re.I).strip()
            try:
                cid = repo.find_company(con, name)["id"]
            except repo.NotFoundError:
                return go("/", f"Add a company name, for example: {words.capitalize()} SynthVolt.", True)
            return build_memo(con, cid) if words == "build memo" else go(f"/company/{cid}/{tab}")
    if row := repo.one(con, "SELECT id FROM companies WHERE lower(brand_name) = ?", (low,)):
        return go(f"/company/{row['id']}")
    return go(
        "/",
        "No company has that name. You can also type: Scan inbox, Screen, Diligence, Build memo, Challenge (each with a company name), or Portfolio update.",
        True,
    )


# Company --------------------------------------------------------------------
def company_view(request: Request, con: sqlite3.Connection, cid: int, tab: str, **data) -> Response:  # noqa: ANN003
    c = repo.company(con, cid)
    last = repo.one(con, "SELECT * FROM screens WHERE company_id=? ORDER BY id DESC LIMIT 1", (cid,))
    blocks = search.places(con, cid)
    main = max((d for d, _ in blocks), default=0)

    def at(page: str | int | None, words: str | None) -> str:
        """The box on the slide where these words stand."""
        number = str(page or "").removeprefix("page ")
        return search.spot(blocks.get((main, int(number)), []), words or "") if number.isdigit() else ""

    around = repo.rows(
        con,
        "SELECT id, brand_name FROM companies WHERE archived=0 AND id NOT IN (SELECT company_id FROM holdings) ORDER BY id",
    )
    here = next((i for i, r in enumerate(around) if r["id"] == cid), None)
    beside = (
        around[here - 1] if here else None,
        around[here + 1] if here is not None and here + 1 < len(around) else None,
    )
    return view(request, f"{tab}.html", c=c, tab=tab, last=last, guide_=GUIDE[tab], at=at, beside=beside, **data)


@app.get("/company/{cid}")
def company(cid: int) -> Response:
    return go(f"/company/{cid}/overview")


@app.get("/company/{cid}/overview")
def overview(request: Request, con: Con, cid: int) -> Response:
    """The whole deal on one page. The model and memo behind it are brought up to date first."""
    repo.company(con, cid)
    m, before, problem = pipelines.ensure_memo(con, cid)
    d = library.deal(con, cid)
    pack = pipelines.run_diligence(con, cid)
    s = screen.evaluate(con, cid)
    x = m["decision"] if m else {}
    checks = [c for c in factcheck.check(con, cid) if c.verdict != "UNCHECKED"]
    table = metrics.table(d.f, d.cell)
    return company_view(
        request,
        con,
        cid,
        "overview",
        d=d,
        f=d.f,
        m_=m,
        x=x,
        problem=problem,
        moved=(before["decision"]["word"], x["word"]) if before and before["decision"]["word"] != x["word"] else None,
        plain_words=report.in_plain_words(d, x, x.get("pre", 0) * INR_PER_USD / 10) if x else [],
        example="EXAMPLE" in x.get("gaps", {}).values(),
        blanks=report.missing_facts(deal_inputs.load(con, cid)) if m else [],
        sales=_sales_chart(d.f),
        returns=_returns_chart(x) if x else "",
        rev=_revenue_chart(x, d.f) if x else "",
        curve=_price_chart(con, cid, x) if x else "",
        checks=checks,
        failed=library.failed(d.f),
        biggest=max([abs(c.gap or 0) for c in checks] + [100]),
        s=s,
        weights=scoring()["weights"],
        pack=pack,
        groups=_grouped([t for t in table if t.value]),
        absent=[t for t in table if not t.value],
        highlights=report.highlights(con, cid),
        notes=repo.rows(con, "SELECT * FROM notes WHERE company_id=? ORDER BY id DESC", (cid,)),
        stages=STAGES,
        similar=library.similar(con, cid),
    )


def _grouped(table: list[metrics.Metric]) -> dict[str, list[metrics.Metric]]:
    out: dict[str, list[metrics.Metric]] = {}
    for m in table:
        out.setdefault(m.group, []).append(m)
    return out


def _sales_chart(f: Facts) -> str:
    """Reported sales, then the founder's plan in dashed bars."""
    past = [(p, r, False) for p, r in f.series("revenue").items()]
    plan: dict[str, sqlite3.Row] = {}
    for r in f.many("forecast_revenue"):
        plan.setdefault(r["period"], r)
    rows = past + [
        (p, r, True) for p, r in sorted(plan.items()) if p.startswith("FY") and (not past or p > past[-1][0])
    ]
    unit = rows[0][1]["unit"] if rows else None
    rows = [r for r in rows if r[1]["unit"] == unit]
    if len(rows) < 2:
        return ""
    return graphs.bars(
        [
            graphs.Bar(
                p.replace("FY20", "FY"),
                r["value"],
                library.shown(r).replace(" Cr", "").replace("₹", "").replace("AED ", ""),
                dashed=later,
                tip=f"{p}: {library.shown(r)}{', planned' if later else ', reported'}. {(r['location'] or '').replace('page', 'Slide')}",
            )
            for p, r, later in rows
        ]
    )


def _returns_chart(x: dict) -> str:
    colors = {"bear": "var(--s1)", "base": "var(--s2)", "bull": "var(--s3)"}
    items = [
        graphs.Bar(
            report.STORY[k],
            x[f"moic_{k}"],
            f"{x[f'moic_{k}']:.1f}x",
            colors[k],
            tip=f"{report.STORY[k]}: {x[f'moic_{k}']:.1f} times the money. Chance {x[f'prob_{k}']:.0%}. The company sells for ${x[f'exit_value_{k}']:,.0f}M.",
        )
        for k in report.STORY
    ]
    items.append(
        graphs.Bar(
            "On average",
            x["moic_w"],
            f"{x['moic_w']:.1f}x",
            "var(--ink)",
            tip=f"Weighted by chance, total loss included: {x['moic_w']:.1f} times the money",
        )
    )
    return graphs.bars(items, (x["hurdle"], f"Our bar, {x['hurdle']:g}x"))


def _revenue_chart(x: dict, f: Facts) -> str:
    plan = report.plan(f)
    series = [
        graphs.Series("Goes badly", x["revenue"]["bear"], "var(--s1)"),
        graphs.Series("As planned", x["revenue"]["base"], "var(--s2)"),
        graphs.Series("Very well", x["revenue"]["bull"], "var(--s3)"),
    ]
    if plan and any(plan):
        series.append(graphs.Series("Founder's plan", plan, "var(--ink)", True))
    return graphs.trend([f"Year {i}" for i in range(1, 8)], series, report.money)


def _price_chart(con: sqlite3.Connection, cid: int, x: dict) -> str:
    rows = deal_inputs.load(con, cid)
    points, ask = whatif.price_curve(rows), whatif.today(rows)["price"]
    solved = x.get("gaps", {}).get("valuation_pre")
    marks = [
        (
            ask,
            x["moic_w"],
            ("Most we could pay" if solved == "SOLVED" else "Example" if solved else "Their price")
            + f", {report.money(ask)}",
        )
    ]
    best = x.get("price_for_hurdle")
    if best and not solved and points[0][0] <= best <= points[-1][0]:
        marks.append((best, x["hurdle"], f"Our limit, {report.money(best)}"))
    return graphs.curve(points, x["hurdle"], marks, report.money)


@app.get("/company/{cid}/ask")
def ask_page(request: Request, con: Con, cid: int, q: str = "", part: int = 0) -> Response:
    d = library.deal(con, cid)
    a = ask.answer(con, cid, q) if q.strip() else None
    pdf = d.document["id"] if d.document and d.document["filename"].lower().endswith(".pdf") else None
    data = {"a": a, "pdf": pdf, "tips": ask.suggestions(d.f)}
    if part:
        return view(request, "answer.html", c=d.row, **data)
    return company_view(request, con, cid, "ask", **data)


@app.get("/company/{cid}/slides")
def slides_page(request: Request, con: Con, cid: int, hit: int = 0) -> Response:
    repo.company(con, cid)
    found = repo.one(con, "SELECT * FROM chunks WHERE id=? AND company_id=?", (hit, cid)) if hit else None
    return company_view(request, con, cid, "slides", items=report.slides(con, cid), found=found)


@app.get("/company/{cid}/model")
def model_page(request: Request, con: Con, cid: int) -> Response:
    repo.company(con, cid)
    m, _, problem = pipelines.ensure_memo(con, cid)
    rows = deal_inputs.load(con, cid)
    if not m:
        return go(f"/company/{cid}/evidence", problem or "There is no model yet.", True)
    x = m["decision"]
    prices, multiples, cells = whatif.grid(rows)
    own = [("When we invest", x["own"]["base"][0])] + [
        (f"After round {r}", v) for r, v in zip("ABC", x["own"]["base"][1:], strict=True) if v
    ]
    kept = []
    for name, v in own:
        if not kept or abs(kept[-1][1] - v) > 1e-9:
            kept.append((name, v))
    return company_view(
        request,
        con,
        cid,
        "model",
        m_=m,
        x=x,
        example="EXAMPLE" in x.get("gaps", {}).values(),
        blanks=report.missing_facts(rows),
        now=whatif.today(rows),
        now_fx=float(rows["fx"]["base"]) / 10,
        returns=_returns_chart(x),
        rev=_revenue_chart(x, Facts(con, cid)),
        curve=_price_chart(con, cid, x),
        cash=graphs.bars([graphs.Bar(f"Y{i}", v, f"{v:,.0f}") for i, v in enumerate(x["cash"], 1)]),
        profit=graphs.bars([graphs.Bar(f"Y{i}", v, f"{v:,.0f}") for i, v in enumerate(x["profit"], 1)]),
        own=graphs.bars([graphs.Bar(n, v * 100, f"{v:.1%}") for n, v in kept]),
        prices=prices,
        multiples=multiples,
        cells=cells,
        specs=deal_inputs.SPECS,
        inputs=rows,
        sheets=load_workbook(m["xlsx_path"], read_only=True).sheetnames if Path(m["xlsx_path"]).exists() else [],
    )


@app.get("/company/{cid}/whatif")
def what_if(request: Request, con: Con, cid: int) -> Response:
    """The same model with a few values changed. Nothing is saved."""
    repo.company(con, cid)
    rows = deal_inputs.load(con, cid)
    try:
        if not rows:
            raise ValueError("there is no model yet")
        change = {k: float(v) for k, v in request.query_params.items() if k in whatif.LIMITS}
        o = whatif.outcome(rows, **change)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, 400)
    hurdle = float(rows["hurdle"]["base"])
    return JSONResponse(
        {
            "moic": f"{o.moic:.1f}x",
            "back": f"₹{o.moic:.2f}",
            "irr": f"{o.irr:.0%}" if o.irr is not None else "None",
            "ours": f"{o.ours:.1%}",
            "loss": f"{o.loss:.0%}",
            "exit": report.money(o.by["base"].exit_value * float(rows["fx"]["base"]) / 10),
            "clears": o.moic >= hurdle - 0.005,
            "bars": _returns_chart(
                {f"moic_{s}": r.moic for s, r in o.by.items()}
                | {f"exit_value_{s}": r.exit_value for s, r in o.by.items()}
                | {f"prob_{s}": v for s, v in o.probs.items()}
                | {"moic_w": o.moic, "hurdle": hurdle}
            ),
        }
    )


@app.post("/company/{cid}/blanks")
def fill_blanks(
    con: Con,
    cid: int,
    person: Text,
    round_size: Text = "",
    valuation_pre: Text = "",
    revenue: Text = "",
    unit: Text = "INR_CR",
) -> Response:
    """Facts the founder gave outside the deck. They stay founder claims."""
    repo.company(con, cid)
    back, given = (
        f"/company/{cid}/overview",
        {"round_size": round_size, "valuation_pre": valuation_pre, "revenue": revenue},
    )
    try:
        if not person.strip():
            raise ValueError("enter your name")
        numbers = {k: float(v.replace(",", "")) for k, v in given.items() if v.strip()}
        if not numbers or min(numbers.values()) <= 0 or unit not in {"INR_CR", "USD_M"}:
            raise ValueError("enter at least one amount above zero")
        for topic, value in numbers.items():
            words = f"{LABELS[topic]} {value:g} {'INR crore' if unit == 'INR_CR' else 'USD million'}, entered by {person.strip()[:60]}"
            add_founder_figure(
                con,
                cid,
                "founder_call",
                topic,
                value,
                unit,
                "last 12 months" if topic == "revenue" else "not stated",
                words,
                date.today().isoformat(),
            )
        screen.run_screen(con, cid)
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go(back, f"Not saved: {exc}", True)
    return go(back, "Saved as founder claims. The model, memo and report now use them.")


@app.get("/company/{cid}/factcheck")
def factcheck_page(request: Request, con: Con, cid: int) -> Response:
    f = Facts(con, cid)
    rows = factcheck.check(con, cid)
    open_ = [c for c in rows if c.verdict == "UNCHECKED"]
    twice = [
        (x, next(c for c in f.all if c["id"] == x["claim_a"]), next(c for c in f.all if c["id"] == x["claim_b"]))
        for x in repo.rows(con, "SELECT * FROM conflicts WHERE company_id=? AND reason LIKE 'the same deck%'", (cid,))
    ]
    document = repo.one(
        con, "SELECT id FROM documents WHERE company_id=? AND filename LIKE '%.pdf' ORDER BY id DESC LIMIT 1", (cid,)
    )
    return company_view(
        request,
        con,
        cid,
        "factcheck",
        rows=rows,
        own=arithmetic_checks(f),
        twice=twice,
        open_=open_,
        sum_=factcheck.summary(con, cid, f),
        questions=[factcheck.question(c.claim, f.company["brand_name"]) for c in open_],
        agent=AGENT_URL,
        doc=document["id"] if document else None,
    )


@app.post("/company/{cid}/factcheck")
def add_source(
    con: Con,
    cid: int,
    claim: Annotated[int, Form()],
    value: Annotated[float, Form()],
    unit: Text,
    publisher: Text,
    url: Text,
    person: Text,
    year: Text = "",
    note: Text = "",
) -> Response:
    back = f"/company/{cid}/factcheck"
    row = repo.one(con, "SELECT 1 FROM market_claims WHERE id=? AND company_id=?", (claim, cid))
    try:
        if row is None:
            raise ValueError("that claim does not belong to this company")
        factcheck.add_benchmark(
            con, claim, value, unit, int(year) if year.strip() else None, publisher, url, note, person
        )
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go(back, f"Not saved: {exc}", True)
    return go(back, "Source added. The claim was compared again.")


@app.post("/company/{cid}/factcheck/{claim}/hide")
def hide_market_claim(con: Con, cid: int, claim: int) -> Response:
    with con:
        con.execute("UPDATE market_claims SET hidden=1 WHERE id=? AND company_id=?", (claim, cid))
    return go(f"/company/{cid}/factcheck", "Removed from the list.")


@app.post("/company/{cid}/fact/{claim}")
def correct(con: Con, cid: int, claim: int, person: Text, value: Text = "") -> Response:
    back = f"/company/{cid}/evidence"
    try:
        if repo.one(con, "SELECT 1 FROM claims WHERE id=? AND company_id=?", (claim, cid)) is None:
            raise ValueError("that fact does not belong to this company")
        correct_claim(con, claim, float(value.replace(",", "")) if value.strip() else None, person)
        screen.run_screen(con, cid)
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go(back, f"Not saved: {exc}", True)
    return go(back, "Corrected. The score was worked out again.")


@app.post("/company/{cid}/note")
def add_note(con: Con, cid: int, body: Text, person: Text) -> Response:
    repo.company(con, cid)
    if not body.strip() or not person.strip():
        return go(f"/company/{cid}/overview", "Write a note and your name.", True)
    with con:
        repo.insert(con, "notes", {"company_id": cid, "body": body.strip()[:4000], "person": person.strip()[:60]})
    return go(f"/company/{cid}/overview", "Note saved.")


@app.post("/company/{cid}/star")
def star(con: Con, cid: int) -> Response:
    row = repo.company(con, cid)
    with con:
        repo.update_company(con, cid, starred=1 - row["starred"])
    return go(
        f"/company/{cid}/overview", "Removed from your favourites." if row["starred"] else "Added to your favourites."
    )


@app.post("/company/{cid}/archive")
def archive(con: Con, cid: int) -> Response:
    row = repo.company(con, cid)
    with con:
        repo.update_company(con, cid, archived=1 - row["archived"])
        repo.audit(con, "investor", "restored" if row["archived"] else "archived", f"company:{cid}")
    if row["archived"]:
        return go(f"/company/{cid}/overview", f"{row['brand_name']} is back in your list.")
    return go("/", f"{row['brand_name']} was moved to the archive. Nothing was deleted.")


@app.post("/company/{cid}/reread")
def reread(con: Con, cid: int) -> Response:
    repo.company(con, cid)
    return RedirectResponse(f"/reading/{jobs.read_company_again([cid]).id}", 303)


@app.post("/company/{cid}/rename")
def rename(con: Con, cid: int, name: Text) -> Response:
    repo.company(con, cid)
    name, back = " ".join(name.split())[:60], f"/company/{cid}/screen"
    if not name:
        return go(back, "Enter a name.", True)
    if repo.one(con, "SELECT 1 FROM companies WHERE lower(brand_name)=lower(?) AND id<>?", (name, cid)):
        return go(back, f"Another company is already called {name}.", True)
    with con:
        repo.update_company(con, cid, brand_name=name)
        repo.audit(con, "investor", "company_renamed", f"company:{cid}")
    return go(f"/company/{cid}/overview", "Name changed.")


@app.get("/company/{cid}/screen")
def screen_page(request: Request, con: Con, cid: int) -> Response:
    repo.company(con, cid)
    s = screen.evaluate(con, cid)
    reply = screen.pass_reply(s.name, s) if s.recommendation == "PASS" else ""
    return company_view(request, con, cid, "screen", s=s, f=Facts(con, cid), reply=reply, weights=scoring()["weights"])


@app.get("/company/{cid}/evidence")
def evidence(request: Request, con: Con, cid: int) -> Response:
    f = Facts(con, cid)
    clash = {i for x in diligence.conflicts(con, cid) for i in (x["claim_a"], x["claim_b"])}
    figures = [(t, LABELS[t]) for t, _, _ in METRICS]
    docs = repo.rows(
        con,
        "SELECT s.*, d.warnings_json FROM sources s LEFT JOIN documents d ON d.source_id=s.id WHERE s.company_id=? ORDER BY s.id",
        (cid,),
    )
    queries = [(q, gate.evaluate(con, cid, q)) for q in gate.suggestions(f.company)]
    return company_view(
        request,
        con,
        cid,
        "evidence",
        f=f,
        relied={r["id"] for r in f.by.values()},
        clash=clash,
        figures=figures,
        docs=docs,
        queries=queries,
        loads=json.loads,
        pdf=repo.one(
            con,
            "SELECT id FROM documents WHERE company_id=? AND filename LIKE '%.pdf' ORDER BY id DESC LIMIT 1",
            (cid,),
        ),
    )


@app.post("/company/{cid}/evidence")
def add_evidence(
    con: Con,
    cid: int,
    kind: Text,
    source_date: Text,
    topic: Text,
    value: Annotated[float, Form()],
    unit: Text,
    excerpt: Text,
    period: Text = "not stated",
    title: Text = "",
    locator: Text = "",
) -> Response:
    repo.company(con, cid)
    try:
        date.fromisoformat(source_date)
        if kind in {"founder_call", "founder_email"}:
            add_founder_figure(con, cid, kind, topic, value, unit, period.strip() or "not stated", excerpt, source_date)
            screen.run_screen(con, cid)
            return go(f"/company/{cid}/evidence", "Saved as a founder claim. It is not proven yet.")
        outcome = add_independent_evidence(
            con,
            cid,
            kind=kind,
            title=title,
            locator=locator,
            source_date=source_date,
            topic=topic,
            value=value,
            unit=unit,
            period=period.strip(),
            excerpt=excerpt,
        )
        screen.run_screen(con, cid)
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go(f"/company/{cid}/evidence", f"Not saved: {exc}", True)
    said = {
        "agrees": "The source agrees with the founder. The claim is now verified.",
        "conflicts": "The source disagrees with the founder. Both figures are kept, and the independent one is now used everywhere.",
        "new": "Saved as a verified figure. There was no founder figure for the same period to compare it with.",
    }
    return go(f"/company/{cid}/{'diligence' if outcome == 'conflicts' else 'evidence'}", said[outcome])


@app.get("/company/{cid}/open-search")
def open_search(con: Con, cid: int, q: str) -> Response:
    """Check and log a search, then hand it to the investor's browser."""
    repo.company(con, cid)
    v = gate.check(con, cid, q)
    return (
        RedirectResponse("https://duckduckgo.com/?q=" + quote(q), 303)
        if v.allowed
        else go(f"/company/{cid}/evidence", f"Blocked: {v.reason}", True)
    )


@app.post("/company/{cid}/query")
def query(con: Con, cid: int, q: Text) -> Response:
    repo.company(con, cid)
    v = gate.check(con, cid, q)
    return go(f"/company/{cid}/evidence", ("Allowed: " if v.allowed else "Blocked: ") + v.reason, not v.allowed)


@app.get("/company/{cid}/diligence")
def diligence_page(request: Request, con: Con, cid: int) -> Response:
    repo.company(con, cid)
    p = pipelines.run_diligence(con, cid)
    return company_view(
        request, con, cid, "diligence", p=p, claims={c["id"]: c for c in p.facts.all}, guide=diligence.CALL_GUIDE
    )


@app.get("/company/{cid}/memo")
def memo_page(request: Request, con: Con, cid: int) -> Response:
    repo.company(con, cid)
    m, _, problem = pipelines.ensure_memo(con, cid)
    return company_view(
        request,
        con,
        cid,
        "memo",
        m_=m,
        problem=problem,
        x=m["decision"] if m else {},
        history=pipelines.memo_history(con, cid),
        deck_slides=json.loads(Path(m["pptx_path"]).with_suffix(".slides.json").read_text(encoding="utf-8"))
        if m
        else [],
        sources=_memo_sources(m, cid) if m else {},
        model=gateway.on(),
    )


def _memo_sources(m: dict, cid: int) -> dict[int, list[tuple[str, str]]]:
    """For each memo slide, links to the facts, Excel cells and deck slides behind it."""
    trace = json.loads(Path(m["pptx_path"]).with_suffix(".trace.json").read_text(encoding="utf-8"))
    names = load_workbook(m["xlsx_path"], read_only=True).sheetnames if Path(m["xlsx_path"]).exists() else []
    out: dict[int, dict[str, str]] = {}
    for x in trace:
        links = out.setdefault(x["slide"], {})
        shown, origin = " ".join(x["shown"].split())[:60], x["origin"]
        if cell := re.fullmatch(r"([^!,]+)!([A-Z]+\d+)", origin):
            if cell[1] in names:
                links[f"{shown} (Excel, {cell[1]} {cell[2]})"] = (
                    f"/memo/{m['id']}/sheet/{names.index(cell[1])}#{cell[2]}"
                )
        elif claim := re.match(r"claims? (\d+)", origin):
            if len(shown) > 2:
                links[shown] = f"/company/{cid}/evidence#c{claim[1]}"
        elif slide := re.match(r"slide (\d+)", origin):
            links[f"{shown} (deck, slide {slide[1]})"] = f"/company/{cid}/slides#p{slide[1]}"
    return {k: list(v.items())[:14] for k, v in out.items()}


@app.post("/company/{cid}/memo/rewrite")
def rewrite_memo(con: Con, cid: int) -> Response:
    repo.company(con, cid)
    if not gateway.on():
        return go("/settings", "Connect your model first.", True)
    return RedirectResponse(f"/reading/{jobs.rewrite_memo(cid).id}", 303)


@app.post("/company/{cid}/memo")
def build_memo(con: Con, cid: int) -> Response:
    repo.company(con, cid)
    try:
        m = pipelines.build_memo(con, cid)
    except (FormulaError, ValueError) as exc:
        return go(f"/company/{cid}/memo", f"Memo not built: {exc}", True)
    return go(
        f"/company/{cid}/memo", f"Memo built. {m['model_checks']} model checks passed and {m['traced']} figures traced."
    )


@app.post("/company/{cid}/input")
def set_input(
    con: Con,
    cid: int,
    key: Text,
    bear: Annotated[float, Form()],
    base: Annotated[float, Form()],
    bull: Annotated[float, Form()],
    person: Text,
) -> Response:
    spec = next((s for s in deal_inputs.SPECS if s.key == key), None)
    scale = 100 if spec and spec.unit == "%" else 1
    try:
        if not person.strip():
            raise ValueError("enter your name")
        deal_inputs.confirm(con, cid, key, bear / scale, base / scale, bull / scale, person.strip())
    except ValueError as exc:
        return go(f"/company/{cid}/model", f"Not saved: {exc}", True)
    return go(f"/company/{cid}/model", f"{spec.label if spec else key} saved. The model and memo now use it.")


@app.get("/company/{cid}/challenge")
def challenge_page(request: Request, con: Con, cid: int) -> Response:
    repo.company(con, cid)
    return company_view(request, con, cid, "challenge", ch=pipelines.run_challenge(con, cid))


@app.post("/company/{cid}/stage")
def stage(con: Con, cid: int, stage: Text, person: Text) -> Response:
    try:
        pipelines.change_stage(con, cid, stage, person)
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go(f"/company/{cid}/screen", f"Not changed: {exc}", True)
    return go(f"/company/{cid}/screen", f"Stage changed to {stage.lower()}. Recorded in the audit log.")


@app.post("/company/{cid}/draft")
def draft(con: Con, cid: int, recipient: Text, subject: Text, body: Text) -> Response:
    repo.company(con, cid)
    if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", recipient.strip()) or not body.strip():
        return go(f"/company/{cid}/screen", "Enter one valid email address and some text.", True)
    drafts.save_draft(con, cid, recipient, subject, body.replace("\r\n", "\n"))
    return go(
        "/approvals", "Draft saved. It needs your approval before it is exported. Nothing is ever sent from here."
    )


# Files ----------------------------------------------------------------------
def _memo(con: sqlite3.Connection, mid: int) -> sqlite3.Row:
    row = repo.one(
        con, "SELECT m.*, c.brand_name FROM memos m JOIN companies c ON c.id=m.company_id WHERE m.id=?", (mid,)
    )
    if row is None or not Path(row["pptx_path"]).exists():
        raise repo.NotFoundError("This memo's files are no longer there. Build the memo again.")
    return row


@app.get("/memo/{mid}/file/{kind}")
def download(con: Con, mid: int, kind: str) -> Response:
    row = _memo(con, mid)
    if kind not in {"xlsx", "pptx"}:
        raise repo.NotFoundError("unknown file")
    path = Path(row[f"{kind}_path"])
    return FileResponse(path, filename=path.name)


@app.get("/memo/{mid}/slides")
def slides(request: Request, con: Con, mid: int) -> Response:
    row = _memo(con, mid)
    content = json.loads(Path(row["pptx_path"]).with_suffix(".slides.json").read_text(encoding="utf-8"))
    return view(request, "present.html", m=row, slides=content)


@app.get("/memo/{mid}/sheet/{index}")
def sheet(request: Request, con: Con, mid: int, index: int) -> Response:
    row = _memo(con, mid)
    values, formulas = load_workbook(row["xlsx_path"], data_only=True), load_workbook(row["xlsx_path"])
    if not 0 <= index < len(values.sheetnames):
        raise repo.NotFoundError("unknown sheet")
    ws, fx = values.worksheets[index], formulas.worksheets[index]
    table = [[(c, fx[c.coordinate].value, _cell(c)) for c in r] for r in ws.iter_rows()]
    return view(request, "sheet.html", m=row, names=values.sheetnames, index=index, table=table)


def _cell(c) -> str:  # noqa: ANN001
    """Show a cell the way Excel would, for the number formats this project writes."""
    v, f = c.value, c.number_format
    if v is None or isinstance(v, bool | str):
        return "" if v is None else str(v).upper() if isinstance(v, bool) else v
    if "%" in f and '"' not in f:
        return f"{v:.1%}" if ".0" in f else f"{v:+.0%}" if f.startswith("+") else f"{v:.0%}"
    if "%" in f:
        return f"{v:.0%} " + f.split('"')[1].strip()
    places = 2 if "0.00" in f else 1 if "0.0" in f else 0
    return f"{v:,.{places}f}" + ("x" if '"x"' in f else "") if f != "0" else f"{v:.0f}"


# Portfolio, approvals and settings -----------------------------------------
@app.get("/portfolio")
def portfolio_page(request: Request, con: Con) -> Response:
    items = portfolio.all_holdings(con)
    trend = {
        h.company_id: spark(
            [r["value"] for r in h.history["revenue"]], [r["value"] for r in h.history.get("plan_revenue", [])]
        )
        for h in items
        if h.history.get("revenue")
    }
    cost, value = (
        sum(h.row["cost_usd_m"] for h in items if h.row),
        sum(h.row["fair_value_usd_m"] for h in items if h.row),
    )
    return view(request, "portfolio.html", items=items, trend=trend, cost=cost, value=value)


@app.get("/portfolio/{cid}")
def holding_page(request: Request, con: Con, cid: int) -> Response:
    h = portfolio.holding(con, cid)
    rev = h.history.get("revenue", [])
    chart = columns([r["as_of"][:7] for r in rev], [("Revenue", [r["value"] for r in rev])], 2.2) if rev else ""
    return view(request, "holding.html", h=h, chart=chart)


@app.get("/approvals")
def approvals(request: Request, con: Con) -> Response:
    items = repo.rows(
        con,
        "SELECT d.*, a.status, a.decided_by, a.decided_at, c.brand_name FROM drafts d JOIN approvals a ON a.id=d.approval_id JOIN companies c ON c.id=d.company_id ORDER BY d.id DESC",
    )
    return view(
        request,
        "approvals.html",
        drafts=items,
        log=repo.rows(con, "SELECT * FROM audit_log ORDER BY id DESC LIMIT 60"),
        queries=repo.rows(
            con, "SELECT DISTINCT query, decision, reason FROM outbound_queries ORDER BY decision DESC, query LIMIT 40"
        ),
    )


@app.post("/draft/{did}/{choice}")
def decide_draft(con: Con, did: int, choice: str, person: Text) -> Response:
    d = repo.one(con, "SELECT * FROM drafts WHERE id=?", (did,))
    if d is None or choice not in {"approve", "reject"}:
        raise repo.NotFoundError("draft not found")
    try:
        with con:
            repo.decide_approval(con, d["approval_id"], choice == "approve", person)
        path = drafts.export_draft(con, did) if choice == "approve" else None
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go("/approvals", f"Not done: {exc}", True)
    return go(
        "/approvals",
        f"Approved. Open {path.name} in your mail program to review and send it yourself."
        if path
        else "Draft rejected.",
    )


@app.get("/draft/{did}/file")
def draft_file(con: Con, did: int) -> Response:
    d = repo.one(con, "SELECT exported_path FROM drafts WHERE id=?", (did,))
    if d is None or not d["exported_path"] or not Path(d["exported_path"]).exists():
        raise repo.NotFoundError("draft file not found")
    return FileResponse(d["exported_path"], filename=Path(d["exported_path"]).name, media_type="message/rfc822")


@app.get("/settings")
def settings(request: Request) -> Response:
    ready, note = gateway.status()
    try:
        connected = gateway.settings()
    except gateway.ModelUnavailableError:
        connected = None
    return view(
        request,
        "settings.html",
        facts=all_facts(),
        cfg=scoring(),
        ready=ready,
        note=note,
        folder=str(data_dir()),
        connected=connected,
        space=storage.report(),
    )


@app.post("/settings/model")
def connect_model(url: Text = "", model: Text = "", key: Text = "") -> Response:
    """Connect a model the investor runs. Its address, name and key stay in the data folder."""
    try:
        gateway.save(url or "http://127.0.0.1:11434", model, key)
    except gateway.ModelUnavailableError as exc:
        return go("/settings", f"Not saved: {exc}.", True)
    if not model.strip():
        return go("/settings", "The model is switched off. The app's own rules handle everything.")
    ready, note = gateway.status()
    return go("/settings", f"Saved. {note}", not ready)


@app.post("/storage/clean")
def clean_storage(con: Con) -> Response:
    freed = storage.clean(con)
    return go("/settings", f"{freed / 1e6:.1f} MB freed. No deck, fact or note was deleted.")


@app.post("/settings/rules")
def set_rules(con: Con, person: Text, target: Text = "", hurdle: Text = "", exclusions: Text = "") -> Response:
    if demo_mode():
        return go("/settings", "The demo uses sample rules. Press Use my own emails first.", True)
    try:
        numbers = [float(x) if x.strip() else None for x in (target, hurdle)]
        save_rules(person, *numbers, [x.strip() for x in re.split(r"[,\n]", exclusions) if x.strip()])
    except ValueError as exc:
        return go("/settings", f"Not saved: {exc}", True)
    with con:
        repo.audit(con, person.strip(), "fund_rules_changed", "settings")
    for row in pipelines.pipeline(con):
        screen.run_screen(con, row["id"])
    return go("/settings", "Your rules are saved, and every company was scored again.")


@app.post("/reset")
def reset() -> Response:
    if not demo_mode():
        return go("/settings", "Reset is only available in demo mode.", True)
    demo.reset()
    return go("/", "Demo reset. The sample inbox is ready to scan.")
