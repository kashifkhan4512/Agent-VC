"""SQLite access. The rules live in schema/*.sql; this module only applies and calls them."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import ROOT, data_dir

SCHEMA_DIR = ROOT / "schema"


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the database with foreign keys on, applying any new migrations."""
    con = sqlite3.connect(str(path or data_dir() / "vc.db"), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:":
        con.execute("PRAGMA journal_mode = WAL")
    _migrate(con)
    return con


def _migrate(con: sqlite3.Connection) -> None:
    done = con.execute("PRAGMA user_version").fetchone()[0]
    for file in sorted(SCHEMA_DIR.glob("[0-9]*.sql")):
        number = int(file.name.split("_")[0])
        if number > done:
            script = file.read_text(encoding="utf-8")
            con.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
