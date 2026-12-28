"""Draws memo slides, in PowerPoint and as web pages at once. What goes on them is decided in `storyline.py`.

Slide text is written with tokens such as {{cell:moic_w|x}} or {{claim:12}}. A digit typed directly into slide text
is refused, so every number can be traced to an Excel cell or a claim. The trace is saved in the speaker notes.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from ..analysis.facts import Facts, show
from .charts import columns, lines
from .workbook import Model

INK, BLUE, DIM, PALE, WHITE, LINE = (
    RGBColor.from_string(c) for c in ("14161A", "1240E0", "5B6275", "EEF2FF", "FFFFFF", "CBD2E8")
)
RED, GREEN, AMBER = (RGBColor.from_string(c) for c in ("B3261E", "1B7F4B", "9A5B00"))
TOKEN = re.compile(r"\{\{(\w+):([^}|]+)(?:\|(\w+))?\}\}")
FORMATS = {
    "x": "{:.1f}x",
    "pct": "{:.0%}",
    "usd": "${:,.1f}M",
    "usd0": "${:,.0f}M",
    "cr": "INR {:,.0f} crore",
    "n": "{:,.0f}",
    "mo": "{:,.0f} months",
    "lakh": "INR {:,.1f} lakh",
}
STATUS = {"VERIFIED": GREEN, "HOLDING": GREEN, "BROKEN": RED, "OPEN": AMBER, "FOUNDER CLAIM": AMBER, "UNKNOWN": DIM}


class DeckError(ValueError):
    """The deck would show a number that cannot be traced."""


@dataclass
class Trace:
    """Fills tokens and remembers where every shown value came from."""

    model: Model
    facts: Facts
    texts: dict[str, tuple[str, str]] = field(default_factory=dict)
    items: list[dict[str, Any]] = field(default_factory=list)
    slide: int = 0

    def free(self, key: str, text: str, origin: str) -> str:
        """Register generated text that already contains sourced numbers, and return its token."""
        self.texts[key] = (text, origin)
        return f"{{{{text:{key}}}}}"

    def fill(self, template: str) -> str:
        if re.search(r"\d", TOKEN.sub("", template)):
            raise DeckError(f"typed number in slide text: {template[:80]}")
        return TOKEN.sub(self._one, template)

    def _one(self, m: re.Match) -> str:
        kind, key, fmt = m[1], m[2], m[3]
        if kind == "cell":
            value, origin = self.model.get(key), self.model.book.at[key]
            shown = FORMATS[fmt or "n"].format(value)
        elif kind in {"claim", "period"}:
            row = next(c for c in self.facts.all if c["id"] == int(key))
            shown = show(row) if kind == "claim" else row["period"]
            origin = f"claim {row['id']} ({row['status'].replace('_', ' ')})"
        else:
            shown, origin = self.texts[key]
        self.items.append({"slide": self.slide, "shown": shown, "origin": origin})
        return shown


def _u(inches: float) -> str:
    """A length as a share of slide width, so the HTML version scales to any screen."""
    return f"{inches / 13.333 * 100:.3f}cqw"


class Deck:
    """Thin layer over python-pptx with one consistent layout."""

    def __init__(self, trace: Trace) -> None:
        self.p, self.t = Presentation(), trace
        self.p.slide_width, self.p.slide_height = Inches(13.333), Inches(7.5)
        self.s: Any = None
        self.web: list[str] = []  # the same slides as HTML, for presenting in a browser

    def slide(self, title: str) -> None:
        self._finish()
        self.t.slide += 1
        self.s = self.p.slides.add_slide(self.p.slide_layouts[5])
        head = self.s.shapes.title
        head.left, head.top, head.width, head.height = Inches(0.6), Inches(0.4), Inches(12.1), Inches(1.0)
        frame = head.text_frame
        frame.word_wrap, frame.vertical_anchor = True, MSO_ANCHOR.TOP
        self._write(frame.paragraphs[0], title, 28, INK, True)
        self.web.append("")
        self._web_text(0.6, 0.4, 12.1, [html.escape(head.text)], 28, INK, True, 0)

    def _web_text(
        self, x: float, y: float, w: float, shown: list[str], size: float, color: RGBColor, bold: bool, gap: int
    ) -> None:
        body = "".join(f'<p style="margin:0 0 {_u(gap / 72)}">{t}</p>' for t in shown)
        self.web[-1] += (
            f'<div class="t" style="left:{_u(x)};top:{_u(y)};width:{_u(w)};font-size:{_u(size / 72)};color:#{color};'
            f'font-weight:{700 if bold else 400}">{body}</div>'
        )

    def text(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        lines: list[str] | str,
        size: int = 16,
        color: RGBColor = INK,
        bold: bool = False,
        bullets: bool = False,
        gap: int = 6,
    ) -> None:
        frame = self.s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
        frame.word_wrap = True
        frame.margin_left = frame.margin_right = 0
        for i, line in enumerate([lines] if isinstance(lines, str) else lines):
            para = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            para.space_after = Pt(gap)
            self._write(para, ("\u2022 " if bullets else "") + line, size, color, bold)
        self._web_text(x, y + 0.05, w, [html.escape(p.text) for p in frame.paragraphs], size, color, bold, gap)

    def _write(self, para: Any, template: str, size: int, color: RGBColor, bold: bool = False) -> None:
        para.alignment = PP_ALIGN.LEFT
        run = para.add_run()
        run.text = self.t.fill(template)
        run.font.size, run.font.bold, run.font.name, run.font.color.rgb = Pt(size), bold, "Calibri", color

    def box(self, x: float, y: float, w: float, h: float, color: RGBColor) -> None:
        shape = self.s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
        shape.fill.solid()
        shape.fill.fore_color.rgb = color
        shape.line.fill.background()
        shape.shadow.inherit = False
        self.web[-1] += f'<div style="left:{_u(x)};top:{_u(y)};width:{_u(w)};height:{_u(h)};background:#{color}"></div>'

    def picture(self, x: float, y: float, w: float, path: Path, url: str, caption: str, tall: float = 9.0) -> float:
        """A picture of one of the founder's own slides, with a thin frame. Returns its height."""
        from PIL import Image

        with Image.open(path) as image:
            ratio = image.height / image.width
        if w * ratio > tall:
            w = tall / ratio
        h = w * ratio
        shape = self.s.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))
        shape.line.color.rgb, shape.line.width = LINE, Pt(0.75)
        shape._element.nvPicPr.cNvPr.set("descr", self.t.fill(caption))
        self.web[-1] += (
            f'<img src="{html.escape(url, True)}" alt="{html.escape(self.t.fill(caption), True)}" '
            f'style="left:{_u(x)};top:{_u(y)};width:{_u(w)};height:{_u(h)};border:1px solid #{LINE}">'
        )
        self.text(x, y + h + 0.05, w, 0.3, caption, 11, DIM)
        return h

    def takeaway(self, text: str) -> None:
        """One line at the foot of the slide: what this means for the decision."""
        self.box(0.6, 6.08, 12.1, 0.72, PALE)
        self.text(0.85, 6.2, 11.6, 0.5, text, 17, INK, True)

    def stat(self, x: float, y: float, w: float, value: str, label: str, color: RGBColor = BLUE) -> None:
        self.text(x, y, w, 0.7, value, 32, color, True)
        self.text(x, y + 0.65, w, 0.6, label, 14, DIM)

    def table(
        self,
        x: float,
        y: float,
        w: float,
        widths: list[float],
        rows: list[list[str]],
        size: int = 13,
        row_h: float = 0.42,
    ) -> None:
        shape = self.s.shapes.add_table(
            len(rows), len(widths), Inches(x), Inches(y), Inches(w), Inches(row_h * len(rows))
        )
        table = shape.table
        shape._element.graphic.graphicData.tbl[0][
            -1
        ].text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # plain style, no banding
        for i, share in enumerate(widths):
            table.columns[i].width = int(Inches(w) * share / sum(widths))
        for r, row in enumerate(rows):
            for c, template in enumerate(row):
                cell = table.cell(r, c)
                cell.margin_left, cell.margin_right, cell.margin_top, cell.margin_bottom = (
                    Inches(0.08),
                    Inches(0.08),
                    Inches(0.05),
                    Inches(0.05),
                )
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.fill.solid()
                cell.fill.fore_color.rgb = BLUE if r == 0 else PALE if r % 2 == 0 else WHITE
                color = WHITE if r == 0 else STATUS.get(template, INK)
                cell.text_frame.word_wrap = True
                self._write(cell.text_frame.paragraphs[0], template, size, color, r == 0 or template in STATUS)
        body = "".join(
            "<tr>"
            + "".join(
                f'<{"th" if r == 0 else "td"} style="width:{widths[c] / sum(widths):.2%};color:#{WHITE if r == 0 else STATUS.get(row[c], INK)}">{html.escape(table.cell(r, c).text)}</{"th" if r == 0 else "td"}>'
                for c in range(len(row))
            )
            + "</tr>"
            for r, row in enumerate(rows)
        )
        self.web[-1] += (
            f'<table style="left:{_u(x)};top:{_u(y)};width:{_u(w)};font-size:{_u(size / 72)};--row:{_u(row_h)}">{body}</table>'
        )

    def chart(
        self,
        kind: Any,
        x: float,
        y: float,
        w: float,
        h: float,
        names: list[str],
        series: list[tuple[str, list[float]]],
        fmt: str,
        origin: str,
    ) -> None:
        data = CategoryChartData(number_format=fmt)
        data.categories = names
        for name, values in series:
            data.add_series(name, values)
        self.t.items.append(
            {"slide": self.t.slide, "shown": f"chart: {', '.join(n for n, _ in series)}", "origin": origin}
        )
        draw = lines if kind == XL_CHART_TYPE.LINE else columns
        self.web[-1] += (
            f'<div style="left:{_u(x)};top:{_u(y)};width:{_u(w)};height:{_u(h)}">{draw(names, series, w / h, "x" if "x" in fmt else "")}</div>'
        )
        chart = self.s.shapes.add_chart(kind, Inches(x), Inches(y), Inches(w), Inches(h), data).chart
        chart.has_legend = len(series) > 1
        if chart.has_legend:
            chart.legend.position, chart.legend.include_in_layout = XL_LEGEND_POSITION.BOTTOM, False
        chart.has_title = False
        chart.font.size, chart.font.name = Pt(13), "Calibri"
        chart.value_axis.has_major_gridlines = False
        chart.value_axis.visible = kind == XL_CHART_TYPE.LINE
        chart.value_axis.tick_labels.number_format, chart.value_axis.tick_labels.number_format_is_linked = fmt, False
        colors = [RGBColor.from_string(c) for c in ("9AA3BD", "1240E0", "0A7E8C")] if len(series) > 1 else [BLUE]
        plot = chart.plots[0]
        if kind == XL_CHART_TYPE.COLUMN_CLUSTERED:
            plot.gap_width, plot.has_data_labels = 60, True
            plot.data_labels.number_format, plot.data_labels.number_format_is_linked = fmt, False
            plot.data_labels.font.size, plot.data_labels.font.bold = Pt(14), True
        for s, color in zip(plot.series, colors, strict=False):
            if kind == XL_CHART_TYPE.LINE:
                s.format.line.color.rgb, s.format.line.width, s.smooth = color, Pt(3), False
            else:
                s.format.fill.solid()
                s.format.fill.fore_color.rgb = color

    def _finish(self) -> None:
        if self.s is None:
            return
        mine = [i for i in self.t.items if i["slide"] == self.t.slide]
        origins = list(dict.fromkeys(i["origin"] for i in mine))
        shown = "Sources: " + (
            "; ".join(origins[:7]) + ("; full list in notes" if len(origins) > 7 else "") if origins else "deal file"
        )
        for x, w, text in ((0.6, 11.3, shown), (12.2, 0.6, str(self.t.slide))):
            frame = self.s.shapes.add_textbox(Inches(x), Inches(7.0), Inches(w), Inches(0.3)).text_frame
            frame.margin_left = 0
            frame.word_wrap = True
            frame.paragraphs[0].alignment = PP_ALIGN.LEFT
            run = frame.paragraphs[0].add_run()
            run.text = text[:210]
            run.font.size, run.font.name, run.font.color.rgb = Pt(10), "Calibri", DIM
            self._web_text(x, 7.02, w, [html.escape(run.text)], 10, DIM, False, 0)
        self.s.notes_slide.notes_text_frame.text = "Where each figure comes from:\n" + "\n".join(
            f"{i['shown'][:90]}  <-  {i['origin']}" for i in mine
        )
