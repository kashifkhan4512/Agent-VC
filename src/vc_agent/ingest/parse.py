"""Turns a file into page text. Reads PDF, PowerPoint, Excel, CSV, email and plain text.

Untrusted input: nothing here executes macros, follows links or opens archives.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from functools import partial
from html.parser import HTMLParser
from pathlib import PurePath

from .layout import PageLayout, Progress, read_pdf

MAX_BYTES = 50 * 1024 * 1024
MAX_PAGES = 300
ALLOWED = {".pdf", ".pptx", ".docx", ".xlsx", ".csv", ".txt", ".md", ".eml"}
SIGNATURES = {".pdf": b"%PDF", ".pptx": b"PK\x03\x04", ".docx": b"PK\x03\x04", ".xlsx": b"PK\x03\x04"}
INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+(instructions|rules)"
    r"|score\s+(this\s+\w+\s+)?5\s*(/|out of)\s*5|mark\s+\w+(\s+\w+){0,3}\s+(as\s+)?verified"
    r"|(system prompt|you are an? (ai|assistant)|as an ai)|recommend\s+(invest|take.meeting)\s+(regardless|always)",
    re.I,
)


class ParseError(ValueError):
    """The file cannot be read safely."""


@dataclass
class Document:
    """Page texts, warnings, and attachments when the file is an email."""

    filename: str
    sha256: str
    pages: list[str]
    warnings: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    attachments: list[tuple[str, bytes]] = field(default_factory=list)
    layouts: list[PageLayout] = field(default_factory=list)  # positions, for PDF and PowerPoint

    @property
    def text(self) -> str:
        return "\n".join(self.pages)


class _VisibleText(HTMLParser):
    """Collects visible text and drops scripts, styles, comments and hidden elements."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.stack: list[tuple[str, bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        hidden = (
            tag in {"script", "style", "head"}
            or "hidden" in a
            or bool(
                re.search(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0", a.get("style", ""), re.I)
            )
        )
        if tag not in {"br", "img", "hr", "meta", "link", "input"}:
            self.stack.append((tag, hidden))
        if tag in {"br", "p", "div", "tr", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if not any(h for _, h in self.stack):
            self.parts.append(data)


def html_to_text(html: str) -> str:
    reader = _VisibleText()
    reader.feed(html)
    return "".join(reader.parts)


def parse(filename: str, data: bytes, progress: Progress | None = None) -> Document:
    """Parse one file. Raises ParseError with a plain reason when it cannot be used."""
    name = PurePath(filename.replace("\\", "/")).name or "file"
    ext = PurePath(name).suffix.lower()
    if ext not in ALLOWED:
        raise ParseError(
            f"{ext or 'This type'} is not supported. Use PDF, Word (DOCX), PowerPoint (PPTX), XLSX, CSV, TXT, MD or EML."
        )
    if not data:
        raise ParseError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise ParseError("The file is larger than 50 MB.")
    if ext in SIGNATURES and not data.startswith(SIGNATURES[ext]):
        raise ParseError(f"The content does not match the {ext} extension.")
    doc = Document(name, hashlib.sha256(data).hexdigest(), [])
    try:
        {
            ".pdf": partial(_pdf, progress=progress),
            ".pptx": _pptx,
            ".docx": _docx,
            ".xlsx": _xlsx,
            ".csv": _csv,
            ".eml": _eml,
        }.get(ext, _text)(doc, data)
    except ParseError:
        raise
    except Exception as exc:  # third-party parsers raise many types; all mean "unreadable"
        raise ParseError(f"The file could not be read ({type(exc).__name__}).") from exc
    if not any(p.strip() for p in doc.pages) and not doc.attachments:
        raise ParseError("No text found. This looks like a scan, and the picture reader could not read it.")
    for number, page in enumerate(doc.pages, 1):
        if not page.strip():
            doc.warnings.append(f"Page {number} has no readable text and may be an image.")
        elif INJECTION.search(page):
            doc.warnings.append(
                f"INJECTION: page {number} contains text that tries to instruct the AI. It was ignored."
            )
    return doc


def _pdf(doc: Document, data: bytes, progress: Progress | None = None) -> None:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ParseError("The PDF is password protected.")
    if len(reader.pages) > MAX_PAGES:
        raise ParseError(f"The PDF has more than {MAX_PAGES} pages.")
    doc.layouts, notes = read_pdf(data, progress)
    doc.warnings += notes
    doc.pages = [p.text for p in doc.layouts]


def _docx(doc: Document, data: bytes) -> None:
    """Word files have no fixed pages, so a new page starts at each main heading or every 45 lines."""
    from docx import Document as Word
    from docx.table import Table

    pages: list[list[str]] = [[]]
    for block in Word(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            pages[-1] += [" ".join(dict.fromkeys(c.text.strip() for c in r.cells)) for r in block.rows]
            continue
        heading = (block.style.name if block.style else "").lower().startswith(("heading 1", "title"))
        if (heading or len(pages[-1]) >= 45) and pages[-1]:
            pages.append([])
        pages[-1] += [ln for ln in block.text.splitlines() if ln.strip()]
    doc.pages = ["\n".join(p) for p in pages if p]


def _pptx(doc: Document, data: bytes) -> None:
    from pptx import Presentation

    def walk(shapes) -> list[str]:  # noqa: ANN001
        out: list[str] = []
        for s in shapes:
            if getattr(s, "shapes", None) is not None:
                out += walk(s.shapes)
            elif s.has_text_frame:
                out.append(s.text_frame.text.replace("\x0b", "\n"))
            elif getattr(s, "has_table", False) and s.has_table:
                out += [" | ".join(c.text for c in r.cells) for r in s.table.rows]
        return out

    doc.pages = ["\n".join(walk(s.shapes)) for s in Presentation(io.BytesIO(data)).slides]


def _xlsx(doc: Document, data: bytes) -> None:
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    for sheet in book.worksheets:
        lines = [
            " | ".join("" if v is None else str(v) for v in r) for r in sheet.iter_rows(values_only=True, max_row=5000)
        ]
        doc.pages.append(f"{sheet.title}\n" + "\n".join(lines))


def _csv(doc: Document, data: bytes) -> None:
    table = csv.reader(io.StringIO(_decode(data)))
    doc.pages = ["\n".join(" | ".join(r) for r in table)]


def _text(doc: Document, data: bytes) -> None:
    doc.pages = [_decode(data)]


def _eml(doc: Document, data: bytes) -> None:
    msg = BytesParser(policy=policy.default).parsebytes(data)
    doc.headers = {k: str(msg.get(k, "")) for k in ("From", "To", "Subject", "Date", "Message-ID")}
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body else ""
    if body and body.get_content_type() == "text/html":
        text = html_to_text(text)
    doc.pages = [text]
    for part in msg.iter_attachments():
        name = part.get_filename() or ""
        if PurePath(name).suffix.lower() in ALLOWED - {".eml"}:
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                doc.attachments.append((PurePath(name).name, payload))
        elif name:
            doc.warnings.append(f"Attachment type not opened: {PurePath(name).suffix or 'unknown'}")


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")
