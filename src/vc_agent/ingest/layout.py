"""Reads PDF pages as positioned pieces of text, and uses free offline OCR when a page is a picture.

Positions matter because decks put a number in one box and its label in another. PDFium is not thread-safe,
so every call goes through one lock.
"""

from __future__ import annotations

import re
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

LOCK = threading.RLock()
OCR_WIDTH = 1600  # pixels; smaller loses footnotes, larger is slower without better figures
MAX_OCR_PAGES = 80
BAD = re.compile("[\ufffd\ue000-\uf8ff]")
Progress = Callable[[int, int, bool], None]


@dataclass
class Cell:
    """One run of text. Coordinates are fractions of the page width, from the top left."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return self.y1 - self.y0


@dataclass
class Para(Cell):
    """Lines of the same size that follow each other."""

    lines: list[str] = field(default_factory=list)
    size: float = 0.0


@dataclass
class PageLayout:
    cells: list[Cell]
    ratio: float  # height divided by width
    ocr: bool = False
    paras: list[Para] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.cells.sort(key=lambda c: (round(c.cy / 0.012), c.x0))
        self.paras = _paragraphs(self.cells)

    @property
    def text(self) -> str:
        return "\n".join(line for p in self.paras for line in p.lines)

    def title(self) -> str:
        """Large or first text in the top third, plus the small heading above it."""
        top = [p for p in self.paras if p.y0 < 0.34 * self.ratio and re.search(r"[A-Za-z]{3}", p.text)]
        if not top:
            return ""
        big = max(p.size for p in top)
        first = min(top, key=lambda p: p.y0)
        picked = [p for p in top if p.size >= 0.8 * big or p is first or (len(p.text) < 40 and p.y0 < first.y0 + 0.08)]
        return " · ".join(p.text for p in picked)[:300]


_reader = None


def ocr_ready() -> bool:
    try:
        import rapidocr  # noqa: F401
    except ImportError:
        return False
    return True


def _ocr(page) -> list[Cell]:  # noqa: ANN001
    """Text in a rendered page. The model files ship with the package, so nothing is downloaded."""
    global _reader
    if _reader is None:
        import logging

        from rapidocr import RapidOCR

        logging.getLogger("RapidOCR").setLevel(logging.ERROR)
        _reader = RapidOCR(params={"Global.log_level": "error"})
    width = page.get_width()
    image = page.render(scale=OCR_WIDTH / width).to_numpy()
    found = _reader(image)
    cells = []
    for box, text, score in zip(
        found.boxes if found.boxes is not None else [], found.txts or [], found.scores or [], strict=False
    ):
        if score < 0.6 or not text.strip():
            continue
        xs, ys = [p[0] / OCR_WIDTH for p in box], [p[1] / OCR_WIDTH for p in box]
        cells.append(Cell(_ocr_fix(text), min(xs), min(ys), max(xs), max(ys)))
    return cells


def _ocr_fix(text: str) -> str:
    """Common misreadings that change nothing about a digit: full-width letters and the rupee sign."""
    text = "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in text)
    text = re.sub(r"(?<![A-Za-z])F(?=\d[\d,.]*\s?(?:cr|lakh|l)\b)", "₹", text, flags=re.I)
    return re.sub(r"(?<=\d)(?=(?:cr|crore|lakh|mn|million|billion|bn)\b)", " ", text, flags=re.I).strip()


def read_pdf(data: bytes, progress: Progress | None = None) -> tuple[list[PageLayout], list[str]]:
    import pypdfium2 as pdfium

    warnings: list[str] = []
    pages: list[PageLayout] = []
    can_ocr, done, blind = ocr_ready(), 0, 0
    with LOCK:
        doc = pdfium.PdfDocument(data)
        try:
            for number in range(len(doc)):
                page = doc[number]
                width, height = page.get_width(), page.get_height()
                cells = _text_cells(page, width, height)
                words = sum(len(c.text.split()) for c in cells)
                broken = len(BAD.findall("".join(c.text for c in cells)))
                needs = broken > 0 or (words < 60 and _picture_share(page, width * height) > 0.3)
                used = False
                if needs and can_ocr and done < MAX_OCR_PAGES:
                    if progress:
                        progress(number + 1, len(doc), True)
                    seen = _ocr(page)
                    done += 1
                    if broken > 0 or sum(len(c.text.split()) for c in seen) > words:
                        cells, used = seen, True
                elif needs:
                    blind += 1
                if progress:
                    progress(number + 1, len(doc), False)
                pages.append(PageLayout(cells, height / width, used))
        finally:
            doc.close()
    if done:
        warnings.append(
            f"READER: {done} of {len(pages)} pages are pictures and were read with OCR. Check their figures."
        )
    if blind:
        warnings.append(f"READER: {blind} pages are pictures and could not be read.")
    return pages, warnings


def _picture_share(page, area: float) -> float:  # noqa: ANN001
    import pypdfium2.raw as raw

    share = 0.0
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
        left, bottom, right, top = obj.get_bounds()
        share += max(0.0, right - left) * max(0.0, top - bottom) / area
    return share


def _text_cells(page, width: float, height: float) -> list[Cell]:  # noqa: ANN001
    """Group single characters into runs. PDFium's own word spacing is unreliable in design tools' exports."""
    import ctypes

    import pypdfium2.raw as raw

    text_page = page.get_textpage()
    runs: list[list[tuple[str, float, float, float, float]]] = [[]]
    rect = raw.FS_RECTF()
    for i in range(text_page.count_chars()):
        char = chr(raw.FPDFText_GetUnicode(text_page, i) or 32)
        char = "-" if char in "\x02\ufffe\u00ad" else char  # PDFium's marks for a hyphen at a line end
        if raw.FPDFText_IsGenerated(text_page, i) == 1 or char in "\r\n\t":
            if char in "\r\n":
                runs.append([])
            elif runs[-1]:
                runs[-1].append((" ", *runs[-1][-1][1:]))  # a hint that a word ends here
            continue
        if not raw.FPDFText_GetLooseCharBox(text_page, i, ctypes.byref(rect)):
            continue
        x0, x1, y0, y1 = (
            rect.left / width,
            rect.right / width,
            (height - rect.top) / width,
            (height - rect.bottom) / width,
        )
        last = runs[-1][-1] if runs[-1] else None
        if last:
            h = max(y1 - y0, last[4] - last[2], 1e-6)
            if abs((y0 + y1) / 2 - (last[2] + last[4]) / 2) > 0.5 * h or not -0.6 * h < x0 - last[3] < 0.9 * h:
                runs.append([])
        runs[-1].append((char, x0, y0, x1, y1))
    cells = [_join(r) for r in runs if any(not c[0].isspace() for c in r)]
    cells.sort(key=lambda c: (round(c.cy / 0.006), c.x0))
    out: list[Cell] = []
    for c in cells:
        p = next((o for o in reversed(out[-12:]) if _same_line(o, c)), None)
        if p is None:
            out.append(c)
            continue
        p.text += (" " if c.x0 - p.x1 > 0.12 * max(p.h, c.h) else "") + c.text
        p.x1, p.y0, p.y1 = max(p.x1, c.x1), min(p.y0, c.y0), max(p.y1, c.y1)
    for c in out:
        c.text = re.sub(r"\s+", " ", c.text.replace("\u00a0", " ").replace("\u00ad", "")).strip()
    return [c for c in out if c.text]


def _join(run: list[tuple[str, float, float, float, float]]) -> Cell:
    """Rebuild the words of one run from the gaps between letters."""
    ink = [c for c in run if not c[0].isspace()]
    h = max(statistics.median([c[4] - c[2] for c in ink]), 1e-6)
    gaps = [b[1] - a[3] for a, b in zip(ink, ink[1:], strict=False)]
    middle = statistics.median(gaps) if gaps else 0.0
    spaced = len(gaps) >= 4 and middle > 0.12 * h  # the whole run is letter-spaced
    text = ink[0][0]
    marks = {id(b) for a, b in zip(run, run[1:], strict=False) if a[0].isspace()}
    for gap, c in zip(gaps, ink[1:], strict=False):
        apart = gap > middle + 0.22 * h if spaced else (id(c) in marks and gap > middle + 0.07 * h) or gap > 0.2 * h
        text += (" " if apart else "") + c[0]
    return Cell(text, ink[0][1], min(c[2] for c in ink), max(c[3] for c in ink), max(c[4] for c in ink))


def _same_line(a: Cell, b: Cell) -> bool:
    big = max(a.h, b.h)
    return abs(a.cy - b.cy) < 0.3 * big and -0.3 * big < b.x0 - a.x1 < 0.35 * big and min(a.h, b.h) > 0.6 * big


def _unspace(text: str) -> str:
    """Undo letter-spaced headings such as 'W H O  W E  A R E'."""
    text = text.replace("\u00a0", " ").replace("\u2009", " ").strip()
    parts = text.split(" ")
    single = sum(len(p) == 1 for p in parts)
    if len(parts) >= 5 and single / len([p for p in parts if p] or [1]) > 0.7:
        text = " ".join(w.replace(" ", "") for w in re.split(r"\s{2,}", text))
    return re.sub(r"\s+", " ", text)


def _paragraphs(cells: list[Cell]) -> list[Para]:
    out: list[Para] = []
    for c in cells:
        size = c.h
        home = None
        for p in reversed(out[-25:]):
            aligned = abs(p.x0 - c.x0) < 1.2 * size or abs(p.cx - c.cx) < 0.8 * size
            numeric = re.fullmatch(r"[\W\d]*\d[\W\d]*\w{0,7}\W*", c.text) or re.fullmatch(
                r"[\W\d]*\d[\W\d]*\w{0,7}\W*", p.lines[-1]
            )
            label = re.fullmatch(r"(?:year|fy|q|phase|stage|month)\s?'?\d[\d\s–-]*[EPFA]?", c.text, re.I)
            if (
                aligned
                and not numeric
                and not label
                and 0.8 < size / (p.size or 1) < 1.25
                and -0.3 * size < c.y0 - p.y1 < 0.75 * size
            ):
                home = p
                break
        if home is None:
            out.append(Para(c.text, c.x0, c.y0, c.x1, c.y1, [c.text], size))
        else:
            home.lines.append(c.text)
            home.text += " " + c.text
            home.x0, home.x1, home.y1 = min(home.x0, c.x0), max(home.x1, c.x1), c.y1
    return out


def from_boxes(boxes: list[tuple[str, float, float, float, float]], ratio: float) -> PageLayout:
    return PageLayout([Cell(_unspace(t), *b) for t, *b in boxes if t.strip()], ratio)


def layout_of_text(text: str) -> PageLayout:
    """Plain text as a page: one line under another."""
    cells, y, last = [], 0.05, ""
    for line in filter(None, (ln.strip() for ln in text.splitlines())):
        if last and len(last) < 60 and not line[0].islower():
            y += 0.03  # a short line followed by a capital is a separate thought, not a wrapped sentence
        cells.append(Cell(line, 0.05, y, 0.05 + 0.008 * len(line), y + 0.018))
        y, last = y + 0.03, line
    return PageLayout(cells, 0.56)


def body_size(page: PageLayout) -> float:
    return statistics.median([p.size for p in page.paras]) if page.paras else 0.0


def page_image(path: Path, number: int, width: int, target: Path) -> Path:
    """Render one page as a JPEG, once. Used for thumbnails and for checking a fact against its slide."""
    if target.exists():
        return target
    import pypdfium2 as pdfium

    with LOCK:
        doc = pdfium.PdfDocument(path)
        try:
            page = doc[number - 1]
            image = page.render(scale=width / page.get_width()).to_pil().convert("RGB")
        finally:
            doc.close()
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "JPEG", quality=82)
    return target
