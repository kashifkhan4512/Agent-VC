"""Reads decks in the background, one at a time, so a page can show progress. Kept in memory only."""

from __future__ import annotations

import logging
import secrets
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import pipelines
from .analysis import screen
from .core import db, repo
from .ingest.parse import ParseError
from .ingest.service import read_again
from .llm import gateway

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="reader")  # PDFium and SQLite both prefer one writer
_jobs: dict[str, Job] = {}
_lock = threading.Lock()


@dataclass
class Item:
    name: str
    state: str = "waiting"  # waiting, reading, done, failed
    page: int = 0
    pages: int = 0
    picture: bool = False
    text: str = ""
    company_id: int | None = None
    company: str = ""


@dataclass
class Job:
    id: str
    items: list[Item] = field(default_factory=list)

    @property
    def finished(self) -> bool:
        return all(i.state in {"done", "failed"} for i in self.items)


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def read_decks(files: list[tuple[str, bytes]]) -> Job:
    """Queue uploaded decks. Each becomes a company, or adds to one already known."""

    def work(item: Item, data: bytes) -> None:
        con = db.connect()
        try:
            result, _ = pipelines.screen_file(con, item.name, data, progress=_progress(item))
            item.company_id, item.company = result.company_id, result.name
            _analyse(con, item)
            item.text = "Already in your library" if result.already_seen else f"{result.claim_count} facts read"
        finally:
            con.close()

    return _start([(Item(name), lambda i, d=data: work(i, d)) for name, data in files])


def read_company_again(company_ids: list[int]) -> Job:
    def work(item: Item) -> None:
        con = db.connect()
        try:
            count = read_again(con, item.company_id or 0, _progress(item))
            screen.run_screen(con, item.company_id or 0)
            _analyse(con, item)
            item.text = f"{count} facts read"
        finally:
            con.close()

    con = db.connect()
    try:
        names = {i: repo.company(con, i)["brand_name"] for i in company_ids}
    finally:
        con.close()
    return _start([(Item(n, company_id=i, company=n), work) for i, n in names.items()])


def rewrite_memo(company_id: int) -> Job:
    """Let the investor's own model improve the memo's wording."""

    def work(item: Item) -> None:
        con = db.connect()
        try:
            item.text = "Your model is rewriting the headlines"
            pipelines.polish_memo(con, company_id)
            item.text = "Memo rewritten"
        finally:
            con.close()

    con = db.connect()
    try:
        name = repo.company(con, company_id)["brand_name"]
    finally:
        con.close()
    return _start([(Item(name, company_id=company_id, company=name), work)])


def _analyse(con: sqlite3.Connection, item: Item) -> None:
    """Everything after reading, so the report is complete the first time it is opened."""
    item.text = "Checking the claims and building the model and memo"
    pipelines.ensure_memo(con, item.company_id or 0)
    if gateway.on():
        item.text = "Your model is improving the memo's wording"
        try:
            pipelines.polish_memo(con, item.company_id or 0)
        except gateway.ModelUnavailableError as exc:
            log.warning("model not used: %s", exc)  # the memo written by the app stays


def _progress(item: Item) -> Callable[[int, int, bool], None]:
    def tell(page: int, pages: int, picture: bool) -> None:
        item.page, item.pages, item.picture = page, pages, picture

    return tell


def _start(tasks: list[tuple[Item, Callable[[Item], None]]]) -> Job:
    job = Job(secrets.token_hex(8), [i for i, _ in tasks])
    with _lock:
        for old in list(_jobs)[:-20]:  # keep the last few results only
            del _jobs[old]
        _jobs[job.id] = job
    for item, task in tasks:
        _pool.submit(_run, item, task)
    return job


def _run(item: Item, task: Callable[[Item], None]) -> None:
    item.state = "reading"
    try:
        task(item)
        item.state = "done"
    except (ParseError, repo.NotFoundError, gateway.ModelUnavailableError) as exc:
        item.state, item.text = "failed", str(exc)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the others
        log.warning("deck could not be read: %s", type(exc).__name__)  # never log deck text
        item.state, item.text = "failed", "This file could not be read."
