"""Email drafts. Saved as .eml files after approval of the exact text. This program cannot send email."""

from __future__ import annotations

import re
import sqlite3
from email.message import EmailMessage
from pathlib import Path

from ..core import repo
from ..core.config import data_dir


def save_draft(con: sqlite3.Connection, company_id: int, recipient: str, subject: str, body: str) -> int:
    """Store a draft and request approval of its exact text. Any edit needs a new approval."""
    subject, recipient = _line(subject), _line(recipient)
    digest = repo.content_hash(recipient, subject, body)
    with con:
        approval = repo.request_approval(con, company_id, "CREATE_DRAFT", digest)
        row = repo.one(
            con,
            "SELECT id FROM drafts WHERE company_id=? AND content_hash=? AND exported_path IS NULL",
            (company_id, digest),
        )
        if row:
            return int(row["id"])
        return repo.insert(
            con,
            "drafts",
            {
                "company_id": company_id,
                "recipient": recipient,
                "subject": subject,
                "body": body,
                "content_hash": digest,
                "approval_id": approval,
            },
        )


def export_draft(con: sqlite3.Connection, draft_id: int) -> Path:
    """Write the approved draft as an .eml file that opens in a mail program ready to review and send by hand."""
    d = repo.one(con, "SELECT * FROM drafts WHERE id = ?", (draft_id,))
    if d is None:
        raise repo.NotFoundError("draft not found")
    if repo.content_hash(d["recipient"], d["subject"], d["body"]) != d["content_hash"]:
        raise ValueError("the text changed after it was submitted for approval")
    msg = EmailMessage()
    msg["To"], msg["Subject"], msg["X-Unsent"] = d["recipient"], d["subject"], "1"
    msg.set_content(d["body"])
    folder = data_dir() / "drafts"
    folder.mkdir(exist_ok=True)
    path = folder / f"draft-{draft_id}.eml"
    with con:  # the database refuses this unless the exact text was approved
        con.execute("UPDATE drafts SET exported_path = ? WHERE id = ?", (str(path), draft_id))
        repo.audit(con, "system", "draft_exported", f"draft:{draft_id}")
        path.write_bytes(bytes(msg))
    return path


def _line(text: str) -> str:
    return re.sub(r"[\r\n]+", " ", text).strip()
