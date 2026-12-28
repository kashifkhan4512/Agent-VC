"""Splits exported mailboxes (.mbox, .eml, or a Google Takeout .zip) and sorts the emails for the investor to pick.

Untrusted input: nothing is executed, zip paths are never used as file names, and unpacked size is capped.
The files wait in a staging folder and are deleted once the investor has chosen or cancelled.
"""

from __future__ import annotations

import hashlib
import json
import mmap
import re
import secrets
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import date
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.parser import BytesHeaderParser, BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePath
from typing import IO
from urllib.parse import unquote

from ..core.config import data_dir
from .parse import ParseError, html_to_text

MAIL_TYPES = {".mbox", ".eml", ".zip"}
MAX_UNPACKED = 30 * 1024**3  # a very large mailbox; stops a zip that unpacks without end
SPARE_DISK = 1024**3
PEEK = 64 * 1024  # how much of a message is read when sorting
KEEP_SECONDS = 24 * 3600
DECKS = (".pptx", ".pdf", ".xlsx")
UNREADABLE_DECKS = (".ppt", ".key", ".docx", ".doc")

PITCH = re.compile(r"\b(rais(e|ing)|pitch|deck|seed|pre-seed|series [a-c]|round)\b", re.I)
INTRO = re.compile(r"\b(introduc\w+|intro\b|meet|connecting you)\b", re.I)
LINK = re.compile(r"https?://\S*(docsend|drive\.google|dropbox|notion|pitch\.com)\S*", re.I)
LINK_HINT = re.compile(rb"docsend|drive\.google|dropbox|notion|pitch\.com|base64")
PAPERWORK = re.compile(
    r"\b(invoice|receipt|statement|payslip|ticket|boarding|itinerary|booking|order|resume|cv|offer letter|otp|bill)\b",
    re.I,
)
# The line that starts each message. The date and the header after it stop ordinary text beginning "From " from matching.
START = re.compile(
    rb"\nFrom \S+ +(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [^\r\n]{10,40}\r?\n"
    rb"(?=[!-9;-~]+:)"
)
ESCAPED = re.compile(rb"^>(>*From )", re.M)
ATTACHED = re.compile(rb"name\*?(?:\d+\*?)?\s*=\s*\"?([^\"\r\n;]{1,300})")
TOKEN = re.compile(r"[0-9a-f]{16}")
NOT_INCOMING = {"spam": "In your spam", "trash": "In your bin", "sent": "Sent by you", "drafts": "Your own draft"}


@dataclass
class Item:
    """One email waiting for a decision. `start` and `end` locate it inside the staged file."""

    file: str
    start: int
    end: int
    key: str
    subject: str = "(no subject)"
    sender: str = ""
    received: str = ""
    decks: list[str] = field(default_factory=list)
    group: str = "other"  # deal, maybe, other or done
    why: str = ""


@dataclass
class Staged:
    token: str
    items: list[Item]
    skipped: list[str]

    def group(self, name: str) -> list[tuple[int, Item]]:
        return [(i, x) for i, x in enumerate(self.items) if x.group == name]


def _root() -> Path:
    path = data_dir() / "imports"
    path.mkdir(exist_ok=True)
    return path


def folder(token: str) -> Path:
    if not TOKEN.fullmatch(token):
        raise ParseError("This import does not exist.")
    return _root() / token


def stage(files: list[tuple[str, IO[bytes]]], seen: set[str], holdings: list[str]) -> Staged:
    """Copy the uploaded mail into staging, split it, and sort every email. Nothing is added to the pipeline."""
    _delete_old()
    token = secrets.token_hex(8)
    target = folder(token)
    target.mkdir()
    try:
        skipped: list[str] = []
        room = min(MAX_UNPACKED, shutil.disk_usage(target).free - SPARE_DISK)
        for name, stream in files:
            room -= _copy(name, stream, target, room, skipped)
        items: list[Item] = []
        known: set[str] = set()
        for path in sorted(target.iterdir()):
            for item in _sort_file(path, seen, holdings):
                if item.key not in known:  # one email can sit under several Gmail labels
                    known.add(item.key)
                    items.append(item)
        if not items:
            raise ParseError("No emails were found in that file. Check that it is the file you got from Gmail.")
        items.sort(key=lambda x: x.received, reverse=True)
        out = Staged(token, items, skipped)
        (target / "index.json").write_text(json.dumps(asdict(out)), encoding="utf-8")
        return out
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


def load(token: str) -> Staged:
    path = folder(token) / "index.json"
    if not path.exists():
        raise ParseError("This import is finished or was deleted. Add the file again to start over.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    return Staged(raw["token"], [Item(**x) for x in raw["items"]], raw["skipped"])


def read(token: str, item: Item) -> bytes:
    """The original bytes of one staged email."""
    path = folder(token) / item.file
    with path.open("rb") as f:
        f.seek(item.start)
        data = f.read(item.end - item.start)
    return ESCAPED.sub(rb"\1", data) if path.suffix == ".mbox" else data


def finish(token: str, result: dict | None = None) -> None:
    """Delete the staged mail. A result, if given, is kept for a day so its page can be opened again."""
    path = folder(token)
    shutil.rmtree(path, ignore_errors=True)
    if result is not None:
        path.mkdir(exist_ok=True)
        (path / "result.json").write_text(json.dumps(result), encoding="utf-8")


def result(token: str) -> dict:
    path = folder(token) / "result.json"
    if not path.exists():
        raise ParseError("This import is not finished, or its result was cleared.")
    return json.loads(path.read_text(encoding="utf-8"))


def _delete_old() -> None:
    for path in _root().iterdir():
        if time.time() - path.stat().st_mtime > KEEP_SECONDS:
            shutil.rmtree(path, ignore_errors=True)


# Unpacking --------------------------------------------------------------------
def _copy(name: str, stream: IO[bytes], target: Path, room: int, skipped: list[str]) -> int:
    ext = PurePath(name).suffix.lower()
    if ext != ".zip":
        return _write(stream, target, ext, room)
    try:
        with zipfile.ZipFile(stream) as z:
            mail = [i for i in z.infolist() if PurePath(i.filename).suffix.lower() in {".mbox", ".eml"}]
            if not mail:
                raise ParseError(f"{PurePath(name).name} has no email in it. In Google Takeout, tick only Mail.")
            used = 0
            for info in mail:
                if info.flag_bits & 1:
                    raise ParseError(f"{PurePath(name).name} is password protected.")
                with z.open(info) as member:
                    used += _write(member, target, PurePath(info.filename).suffix.lower(), room - used)
            return used
    except (zipfile.BadZipFile, NotImplementedError, EOFError) as exc:
        raise ParseError(f"{PurePath(name).name} is damaged or did not finish downloading. Download it again.") from exc


def _write(stream: IO[bytes], target: Path, ext: str, room: int) -> int:
    """Copy to a file named by us, never by the sender. Stops when the space allowed runs out."""
    size, path = 0, target / f"{len(list(target.iterdir())):05d}{ext}"
    with path.open("wb") as out:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > room:
                raise ParseError("There is not enough free disk space for this mailbox. Export fewer emails.")
            out.write(chunk)
    return size


def _sort_file(path: Path, seen: set[str], holdings: list[str]) -> list[Item]:
    if path.stat().st_size == 0:
        return []
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        if path.suffix == ".eml":
            return _sort_eml(path, mm[:], seen, holdings)
        first = START.match(b"\n" + mm[:2000].lstrip(b"\xef\xbb\xbf\r\n"))
        if first is None:
            raise ParseError("One .mbox file is not a real mailbox file. Export it from Google Takeout again.")
        lead = len(mm[:2000]) - len(mm[:2000].lstrip(b"\xef\xbb\xbf\r\n"))
        begins, ends = [lead + first.end() - 1], []
        for m in START.finditer(mm, begins[0]):
            ends.append(m.start())
            begins.append(m.end())
        ends.append(len(mm))
        return [_sort(path.name, mm, a, b, seen, holdings) for a, b in zip(begins, ends, strict=True)]


def _sort_eml(path: Path, data: bytes, seen: set[str], holdings: list[str]) -> list[Item]:
    """One saved email. If it only carries other emails (Gmail's "Forward as attachment"), take those instead."""
    inner = []
    if b"message/rfc822" in data or b".eml" in data:
        try:
            for part in BytesParser(policy=policy.default).parsebytes(data).iter_attachments():
                if part.get_content_type() == "message/rfc822":
                    inner.append(part.get_content().as_bytes())
                elif PurePath(part.get_filename() or "").suffix.lower() == ".eml":
                    inner.append(part.get_payload(decode=True))
        except Exception:  # noqa: BLE001 - a malformed wrapper is treated as one ordinary email
            inner = []
    if not inner:
        return [_sort(path.name, data, 0, len(data), seen, holdings)]
    out = []
    for n, message in enumerate(x for x in inner if x):
        file = path.with_name(f"{path.stem}-{n:04d}.eml")
        file.write_bytes(message)
        out.append(_sort(file.name, message, 0, len(message), seen, holdings))
    return out


# Sorting ----------------------------------------------------------------------
def _sort(file: str, data: bytes | mmap.mmap, start: int, end: int, seen: set[str], holdings: list[str]) -> Item:
    peek = data[start : min(end, start + PEEK)]
    head = BytesHeaderParser(policy=policy.compat32).parsebytes(peek)

    def get(name: str) -> str:
        try:
            return " ".join(str(make_header(decode_header(str(head.get(name, ""))))).split())
        except Exception:  # noqa: BLE001 - bad encodings are common in real mail
            return " ".join(str(head.get(name, "")).split())

    # Must equal the key the inbox scan stores, so the same email is never read twice.
    key = get("Message-ID") or hashlib.sha256(ESCAPED.sub(rb"\1", data[start:end])).hexdigest()
    names = [_filename(m[1]) for m in ATTACHED.finditer(data, start, end)]
    item = Item(file, start, end, key, get("Subject") or "(no subject)", get("From"))
    item.decks = list(dict.fromkeys(n for n in names if n.lower().endswith(DECKS)))
    try:
        item.received = parsedate_to_datetime(get("Date")).date().isoformat()
    except (TypeError, ValueError):
        item.received = date.today().isoformat()
    labels = {x.strip().strip('"').lower() for x in get("X-Gmail-Labels").split(",")}
    item.group, item.why = _group(item, names, labels, bool(head.get("List-Unsubscribe")), peek, seen, holdings)
    return item


def _group(
    item: Item, names: list[str], labels: set[str], bulk: bool, peek: bytes, seen: set[str], holdings: list[str]
) -> tuple[str, str]:
    if item.key in seen:
        return "done", "Already read"
    for label, why in NOT_INCOMING.items():
        if label in labels:
            return "other", why
    who = f"{item.subject} {item.sender}".lower()
    if "update" in item.subject.lower() and any(h.lower() in who for h in holdings):
        return "deal", "Update from a company you own"
    if bulk and not item.decks:
        return "other", "Newsletter or automatic email"
    opened = any(n.lower().endswith(UNREADABLE_DECKS) for n in names)
    if not (item.decks or opened or LINK_HINT.search(peek)):
        return "other", "No deck found"  # most mail stops here, before the slower reading of the text
    body = _body(peek)
    talks = bool(PITCH.search(f"{item.subject} {body}") or INTRO.search(item.subject))
    if item.decks:
        if PAPERWORK.search(item.subject):
            return "maybe", "Has a document, but looks like paperwork"
        if bulk:
            return "maybe", "Has a document, but was sent to a mailing list"
        return ("deal", "Sounds like fundraising, deck attached") if talks else ("maybe", "Has a document attached")
    if talks and LINK.search(body):
        return "deal", "The deck is behind a link you need to open"
    if talks and opened:
        return "maybe", "The attachment is a type this app cannot open. Ask for a PDF"
    return "other", "No deck found"


def _filename(raw: bytes) -> str:
    text = unquote(re.sub(r"^[\w-]*'[\w-]*'", "", raw.decode("utf-8", "replace").strip()))
    try:
        text = str(make_header(decode_header(text)))
    except Exception:  # noqa: BLE001 - keep the undecoded name
        return PurePath(text.replace("\\", "/")).name
    return PurePath(text.replace("\\", "/")).name


def _body(peek: bytes) -> str:
    """First part of the visible text. Good enough for sorting; the full email is parsed only if picked."""
    try:
        msg = BytesParser(_class=EmailMessage, policy=policy.default).parsebytes(peek)
        part = msg.get_body(preferencelist=("plain", "html"))
        text = part.get_content() if part else ""
        return html_to_text(text) if part and part.get_content_type() == "text/html" else text
    except Exception:  # noqa: BLE001 - truncated or malformed mail
        return ""
