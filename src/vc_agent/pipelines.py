"""The six investor commands. The command line and the web app both call these functions."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import IO

from . import storage
from .analysis import challenge, diligence, recommend, screen
from .analysis.facts import Facts
from .core import repo
from .core.config import data_dir, fact
from .finance import inputs as deal_inputs
from .finance import whatif
from .ingest import mailbox
from .ingest.layout import Progress
from .ingest.mailbox import DECKS, INTRO, LINK, PITCH
from .ingest.parse import Document, ParseError, parse
from .ingest.service import IngestResult, ingest_document, ingest_file
from .llm import gateway
from .memo import storyline, workbook
from .memo.formula import FormulaError
from .portfolio import service as portfolio

log = logging.getLogger(__name__)


@dataclass
class ScanReport:
    new: int = 0
    skipped: int = 0
    screened: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def inbox_dir() -> Path:
    path = data_dir() / "inbox"
    path.mkdir(exist_ok=True)
    return path


def scan_inbox(con: sqlite3.Connection) -> ScanReport:
    """Read .eml files in the inbox folder, sort them, and screen each new company. Safe to run again."""
    report = ScanReport()
    for path in sorted(inbox_dir().glob("*.eml")):
        try:
            doc = parse(path.name, path.read_bytes())
        except ParseError as exc:
            report.problems.append(f"{path.name}: {exc}")
            continue
        key = " ".join(doc.headers.get("Message-ID", "").split()) or doc.sha256
        if repo.one(con, "SELECT 1 FROM inbox_items WHERE message_key = ?", (key,)):
            report.skipped += 1
            continue
        try:
            name = _take(con, doc, key, report)
        except (ParseError, sqlite3.IntegrityError) as exc:
            report.problems.append(f"{path.name}: {exc}")
            continue
        report.new += 1
        if name:
            report.screened.append(name)
    return report


def _take(con: sqlite3.Connection, doc: Document, key: str, report: ScanReport, chosen: bool = False) -> str | None:
    """Store one email and screen its company, if it has one."""
    with con:
        name = _handle_mail(con, doc, key, report, chosen)
    if name:
        screen.run_screen(con, repo.find_company(con, name)["id"])
    return name


def stage_mail(con: sqlite3.Connection, files: list[tuple[str, IO[bytes]]]) -> mailbox.Staged:
    """Split an exported mailbox and sort it, so the investor can choose which emails to read."""
    seen = {r["message_key"] for r in repo.rows(con, "SELECT message_key FROM inbox_items")}
    owned = [
        r["brand_name"]
        for r in repo.rows(con, "SELECT brand_name FROM companies c JOIN holdings h ON h.company_id = c.id")
    ]
    return mailbox.stage(files, seen, owned)


def import_mail(con: sqlite3.Connection, token: str, picks: set[int]) -> dict:
    """Read only the chosen emails, then delete the uploaded mailbox. One bad email never stops the rest."""
    staged, outcomes = mailbox.load(token), []
    for number, item in enumerate(staged.items):
        if number not in picks or item.group == "done":
            continue
        report, done = ScanReport(), {"subject": item.subject, "sender": item.sender}
        try:
            data = mailbox.read(token, item)
            doc = parse("email.eml", data)
            doc.filename = f"mail-{doc.sha256[:16]}.eml"
            name = _take(con, doc, item.key, report, chosen=True)
            (inbox_dir() / doc.filename).write_bytes(data)
            row = repo.one(con, "SELECT * FROM inbox_items WHERE message_key = ?", (item.key,))
            done |= {"kind": row["kind"], "text": row["reason"], "company_id": row["company_id"], "name": name}
        except (ParseError, sqlite3.IntegrityError) as exc:
            done |= {"kind": "FAILED", "text": str(exc), "company_id": None, "name": None}
        except Exception as exc:  # noqa: BLE001 - real mail breaks parsers in ways we cannot list
            log.warning("email could not be read: %s", type(exc).__name__)  # never log what the email says
            done |= {"kind": "FAILED", "text": "This email could not be read.", "company_id": None, "name": None}
        outcomes.append(done)
    result = {"outcomes": outcomes, "left": len(staged.items) - len(outcomes)}
    mailbox.finish(token, result)
    with con:
        repo.audit(con, "investor", "mail_imported", f"import:{token} read:{len(outcomes)} left:{result['left']}")
    return result


def _handle_mail(
    con: sqlite3.Connection, doc: Document, key: str, report: ScanReport, chosen: bool = False
) -> str | None:
    """Sort one email. `chosen` means the investor picked it, so any attached document is treated as a deck."""
    subject, sender = doc.headers["Subject"], doc.headers["From"]
    try:
        received = parsedate_to_datetime(doc.headers["Date"]).date().isoformat()
    except (TypeError, ValueError):
        received = date.today().isoformat()
    owner = next(
        (
            c
            for c in repo.rows(con, "SELECT c.* FROM companies c JOIN holdings h ON h.company_id=c.id")
            if c["brand_name"].lower() in f"{subject} {sender}".lower()
        ),
        None,
    )
    company_id, name, referrer = None, None, None
    if owner and "update" in subject.lower():
        kind, reason, company_id = "FOUNDER_UPDATE", "From a portfolio company, subject mentions an update", owner["id"]
        month_end = date.fromisoformat(received).replace(day=1) - timedelta(days=1)
        portfolio.record_update(con, owner["id"], doc, f"inbox:{doc.filename}", received, month_end.isoformat())
    elif doc.attachments and (chosen or PITCH.search(subject + " " + doc.text) or INTRO.search(subject)):
        warm = bool(INTRO.search(subject))
        kind, reason = (
            ("WARM_INTRO", "Introduction with a deck attached")
            if warm
            else ("PITCH", "Fundraising email with a deck attached" if not chosen else "You chose this email")
        )
        referrer = re.sub(r"\s*<.*", "", sender).strip('" ') if warm else None
        rank = {ext: n for n, ext in enumerate(DECKS)}
        filename, data = min(doc.attachments, key=lambda a: rank.get(Path(a[0]).suffix.lower(), len(rank)))
        attached = parse(filename, data)
        attached.warnings += [w for w in doc.warnings if w.startswith("INJECTION")]
        result = ingest_document(con, attached, data, None, "deck", received)
        company_id, name = result.company_id, result.name
    elif LINK.search(doc.text):
        kind, reason = "NEEDS_YOU", "The deck is behind a link. Please download it and upload it here"
        report.problems.append(f"{subject}: deck is behind a link")
    elif chosen:
        kind, reason = "NEEDS_YOU", "There is no deck this app can open. Ask the founder for a PDF or PowerPoint file"
    else:
        kind, reason = "OTHER", "No deck and no portfolio company found"
    repo.insert(
        con,
        "inbox_items",
        {
            "message_key": key,
            "sender": sender,
            "subject": subject,
            "kind": kind,
            "reason": reason,
            "company_id": company_id,
            "referrer": referrer,
            "received": received,
        },
    )
    return name


def screen_file(
    con: sqlite3.Connection,
    filename: str,
    data: bytes,
    company_id: int | None = None,
    kind: str = "deck",
    progress: Progress | None = None,
) -> tuple[IngestResult, screen.Screen]:
    result = ingest_file(con, filename, data, company_id, kind, progress=progress)
    return result, screen.run_screen(con, result.company_id)


def pipeline(con: sqlite3.Connection) -> list[dict]:
    """Ranked list of companies under review, best first. Warm introductions break ties."""
    sql = """SELECT c.*, s.score_low, s.score_high, s.recommendation, s.reasons_json, i.referrer, i.received
             FROM companies c JOIN screens s ON s.id = (SELECT max(id) FROM screens WHERE company_id = c.id)
             LEFT JOIN inbox_items i ON i.id = (SELECT min(id) FROM inbox_items WHERE company_id = c.id)
             WHERE c.id NOT IN (SELECT company_id FROM holdings)"""
    out = []
    for r in repo.rows(con, sql):
        by = repo.relied_claims(con, r["id"])
        waiting = (date.today() - date.fromisoformat(r["received"])).days if r["received"] else None
        out.append(
            {
                **dict(r),
                "reasons": json.loads(r["reasons_json"]),
                "waiting": waiting,
                "line": by["one_liner"]["statement"] if "one_liner" in by else "",
            }
        )
    order = {"TAKE_MEETING": 0, "TRACK": 1, "PASS": 2}
    return sorted(
        out, key=lambda r: (order[r["recommendation"]], -(r["score_low"] + r["score_high"]), r["referrer"] is None)
    )


@dataclass
class DiligencePack:
    facts: Facts
    beliefs: list[sqlite3.Row]
    flags: list[diligence.Flag]
    conflicts: list[sqlite3.Row]
    requests: list[tuple[str, str, str]]
    questions: list[str]
    coverage: list[tuple[str, int, int, int]]


def run_diligence(con: sqlite3.Connection, company_id: int) -> DiligencePack:
    diligence.ensure_beliefs(con, company_id)
    f = Facts(con, company_id)
    beliefs, flags = diligence.update_verdicts(con, f), diligence.red_flags(con, f)
    diligence.save_flags(con, company_id, flags)
    return DiligencePack(
        f,
        beliefs,
        flags,
        diligence.conflicts(con, company_id),
        diligence.data_room_requests(f),
        diligence.founder_questions(f, flags),
        diligence.coverage(f),
    )


MODEL_VERSION = "0.5"  # change it when the model or the deck changes, so older memos are rebuilt
_building = threading.Lock()


def ensure_memo(con: sqlite3.Connection, company_id: int) -> tuple[dict | None, dict | None, str]:
    """The newest memo, built now if there is none or the evidence has changed. Returns (memo, the one before, problem)."""
    old = latest_memo(con, company_id)
    if old and not old["outdated"] and Path(old["pptx_path"]).exists():
        return old, None, ""
    with _building:
        old = latest_memo(con, company_id)  # another tab may have built it while we waited
        if old and not old["outdated"] and Path(old["pptx_path"]).exists():
            return old, None, ""
        try:
            return build_memo(con, company_id), old, ""
        except (FormulaError, ValueError) as exc:
            log.warning("memo not built: %s", type(exc).__name__)
            return old, None, f"The memo could not be built: {exc}"


def evidence_mark(con: sqlite3.Connection, company_id: int) -> str:
    """Changes whenever claims, statuses, conflict choices or model inputs change, so an old memo can be marked out of date."""
    parts = [
        str([tuple(r) for r in repo.rows(con, sql, (company_id,))])
        for sql in (
            "SELECT id, status FROM claims WHERE company_id = ? ORDER BY id",
            "SELECT id, relied_on FROM conflicts WHERE company_id = ? ORDER BY id",
            "SELECT key, bear, base, bull FROM deal_inputs WHERE company_id = ? AND status = 'CONFIRMED' ORDER BY key",
        )
    ]
    rules = str(fact("fund.return_hurdle_moic").value)
    return repo.content_hash(*parts, rules, MODEL_VERSION)[:16]


def build_memo(con: sqlite3.Connection, company_id: int, writer: storyline.Writer | None = None, by: str = "") -> dict:
    """Excel first, then the deck. The deck is only written if every model check passes."""
    pack = run_diligence(con, company_id)
    result = screen.run_screen(con, company_id)
    excluded = any(g.startswith("Hard exclusion") for g in result.gates)
    deal_inputs.ensure_inputs(con, company_id, rebuild=True)
    folder = data_dir() / "out"
    stem = re.sub(r"[^\w-]+", "-", result.name).strip("-") or f"company-{company_id}"
    count = repo.one(con, "SELECT count(*) AS n FROM memos WHERE company_id = ?", (company_id,))
    version = (count["n"] if count else 0) + 1
    xlsx, pptx = folder / f"{stem}-model-v{version}.xlsx", folder / f"{stem}-memo-v{version}.pptx"
    model = workbook.build(con, company_id, xlsx)
    decision = recommend.decide(con, Facts(con, company_id), pack.flags, excluded)
    trace, sections = storyline.build(con, company_id, model, decision, pptx, data_dir(), writer)
    summary = (
        asdict(decision)
        | {
            k: model.get(k)
            for k in ("moic_w", "irr_w", "fund_exit", "entry_own", "exit_own", "cheque", "pre", "prob_loss")
        }
        | {
            f"{k}_{s}": model.get(f"{k}_{s}")
            for k in ("moic", "irr", "proceeds", "exit_value", "prob")
            for s in workbook.SCENARIOS
        }
    )
    summary["sections"], summary["writer"] = sections, by
    rows = deal_inputs.load(con, company_id)
    summary["price_for_hurdle"] = whatif.price_for_hurdle(rows, decision.hurdle)
    summary["cash"] = [model.get(f"cash_{y}") for y in range(1, 8)]
    summary["profit"] = [model.get(f"ebitda_{y}") for y in range(1, 8)]
    summary["own"] = {s: [model.get(f"own_{s}_{i}") for i in range(4)] for s in workbook.SCENARIOS}
    summary["revenue"] = {s: [model.get(f"rev_{s}_{y}") for y in range(1, 8)] for s in workbook.SCENARIOS}
    with con:
        repo.insert(
            con,
            "memos",
            {
                "company_id": company_id,
                "created_at": repo.now(),
                "decision_json": json.dumps(summary),
                "xlsx_path": str(xlsx),
                "pptx_path": str(pptx),
                "evidence_mark": evidence_mark(con, company_id),
                "model_checks": len(model.checks),
                "traced": len(trace),
            },
        )
        repo.audit(con, "system", "memo_built", f"company:{company_id} version:{version}")
    storage.prune_memos(con, company_id)
    return latest_memo(con, company_id) or {}


def polish_memo(con: sqlite3.Connection, company_id: int) -> dict:
    """Build the memo again with headlines improved by the investor's own model. New numbers are refused by the gateway."""
    return build_memo(con, company_id, gateway.rewrite, gateway.settings().model or "")


def latest_memo(con: sqlite3.Connection, company_id: int) -> dict | None:
    row = repo.one(con, "SELECT * FROM memos WHERE company_id = ? ORDER BY id DESC LIMIT 1", (company_id,))
    if row is None:
        return None
    return {
        **dict(row),
        "decision": json.loads(row["decision_json"]),
        "outdated": row["evidence_mark"] != evidence_mark(con, company_id),
    }


def memo_history(con: sqlite3.Connection, company_id: int) -> list[dict]:
    return [
        {**dict(r), "decision": json.loads(r["decision_json"])}
        for r in repo.rows(con, "SELECT * FROM memos WHERE company_id = ? ORDER BY id DESC", (company_id,))
    ]


def run_challenge(con: sqlite3.Connection, company_id: int) -> challenge.Challenge:
    return challenge.run(con, company_id)


def change_stage(con: sqlite3.Connection, company_id: int, stage: str, person: str) -> None:
    """Move a deal after an explicit human decision. The database checks the approval and uses it once."""
    if stage not in {"PASSED", "TRACKING", "MEETING", "DILIGENCE", "IC", "INVESTED"}:
        raise ValueError("unknown stage")
    if repo.company(con, company_id)["stage"] == stage:
        return
    with con:
        approval = repo.request_approval(con, company_id, "STAGE_CHANGE", stage)
        repo.decide_approval(con, approval, True, person)
        repo.update_company(con, company_id, stage=stage)
