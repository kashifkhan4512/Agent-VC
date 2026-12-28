"""How much space the data takes, and what can be cleared without losing anything."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .core import repo
from .core.config import data_dir

KEEP = 3  # memo files kept for each company; the answers of older versions stay in the database


@dataclass(frozen=True)
class Use:
    name: str
    size: int
    note: str


def _size(path: Path) -> int:
    return (
        sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
        if path.is_dir()
        else path.stat().st_size
        if path.exists()
        else 0
    )


def report() -> list[Use]:
    home = data_dir()
    return [
        Use("Decks and documents", _size(home / "files"), "The originals. Never cleared."),
        Use("Facts, slide text and search", _size(home / "vc.db"), "The database."),
        Use("Memos and Excel models", _size(home / "out"), f"The last {KEEP} versions for each company."),
        Use("Slide pictures", _size(home / "slides"), "Made again when needed."),
    ]


def prune_memos(con: sqlite3.Connection, company_id: int | None = None, keep: int = KEEP) -> int:
    """Delete the files of older memo versions. Returns the bytes freed."""
    freed, seen = 0, {}
    folder = (data_dir() / "out").resolve()
    for r in repo.rows(con, "SELECT * FROM memos ORDER BY id DESC"):
        seen[r["company_id"]] = seen.get(r["company_id"], 0) + 1
        if seen[r["company_id"]] <= keep or (company_id and r["company_id"] != company_id):
            continue
        deck = Path(r["pptx_path"])
        for path in (Path(r["xlsx_path"]), deck, deck.with_suffix(".slides.json"), deck.with_suffix(".trace.json")):
            if path.exists() and path.resolve().parent == folder:
                freed += path.stat().st_size
                path.unlink()
    return freed


def clean(con: sqlite3.Connection) -> int:
    """Clear older memo files and slide pictures, then compact the database."""
    freed = prune_memos(con)
    for path in (data_dir() / "slides").glob("*.jpg"):
        freed += path.stat().st_size
        path.unlink()
    before = _size(data_dir() / "vc.db")
    con.execute("INSERT INTO chunk_index(chunk_index) VALUES ('optimize')")
    con.commit()
    con.execute("VACUUM")
    return freed + max(0, before - _size(data_dir() / "vc.db"))


def backup(con: sqlite3.Connection, target: Path) -> Path:
    """A consistent copy of the database, safe while the app runs."""
    target.parent.mkdir(parents=True, exist_ok=True)
    copy = sqlite3.connect(target)
    try:
        con.backup(copy)
    finally:
        copy.close()
    return target
