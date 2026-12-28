"""SVG charts for the report. Text stays in the page's ink, and every mark carries a hint for the pointer."""

from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import dataclass

W = 480.0


@dataclass(frozen=True)
class Bar:
    label: str
    value: float
    shown: str
    color: str = "var(--c2)"
    dashed: bool = False
    tip: str = ""


def _t(x: float, y: float, s: str, size: int = 14, anchor: str = "middle", weight: int = 400, dim: bool = False) -> str:
    fill = "var(--dim)" if dim else "currentColor"
    return f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}" fill="{fill}" stroke="var(--bg)" stroke-width="4" stroke-linejoin="round" paint-order="stroke">{html.escape(s)}</text>'


def _svg(h: float, body: str, name: str) -> str:
    return f'<svg class="graph" viewBox="0 0 {W:.0f} {h:.0f}" role="img" aria-label="{html.escape(name, True)}">{body}</svg>'


def _tip(text: str) -> str:
    return f' data-tip="{html.escape(text, True)}"' if text else ""


def _column(x: float, w: float, top: float, base: float) -> str:
    """A bar with rounded ends away from the baseline."""
    h, r = abs(base - top), min(4.0, w / 2, abs(base - top))
    if h < 0.5:
        return f"M{x:.1f} {base:.1f}h{w:.1f}"
    s = 1 if top < base else -1
    return (
        f"M{x:.1f} {base:.1f}V{top + s * r:.1f}Q{x:.1f} {top:.1f} {x + r:.1f} {top:.1f}H{x + w - r:.1f}"
        f"Q{x + w:.1f} {top:.1f} {x + w:.1f} {top + s * r:.1f}V{base:.1f}Z"
    )


def bars(items: list[Bar], line: tuple[float, str] | None = None, height: float = 260) -> str:
    """Columns from a zero baseline, with an optional reference line. Values below zero hang down."""
    top, floor = 30.0, height - 30
    high = max([i.value for i in items] + [line[0] if line else 0, 0.0]) or 1.0
    low = min([i.value for i in items] + [0.0])
    if low < 0:
        floor -= 16

    def y(v: float) -> float:
        return floor - (v - low) / (high - low) * (floor - top)

    step, zero, body, words = W / len(items), y(0), "", ""
    wide = min(step * 0.56, 64)
    for n, b in enumerate(items):
        x, at = (n + 0.5) * step, y(b.value)
        look = (
            f'fill="{b.color}" fill-opacity=".12" stroke="{b.color}" stroke-width="2" stroke-dasharray="5 4"'
            if b.dashed
            else f'fill="{b.color}"'
        )
        body += f'<g{_tip(b.tip or f"{b.label}: {b.shown}")}><rect x="{n * step:.1f}" y="0" width="{step:.1f}" height="{height:.0f}" fill="transparent"/><path d="{_column(x - wide / 2, wide, at, zero)}" {look}/></g>'
        words += _t(x, at - 8 if b.value >= 0 else at + 17, b.shown, 15 if len(items) < 7 else 13, weight=650)
        words += _t(x, height - 8, b.label, 14 if len(items) < 7 else 13, dim=True)
    body += f'<line x1="0" x2="{W:.0f}" y1="{zero:.1f}" y2="{zero:.1f}" stroke="currentColor" stroke-opacity=".35"/>'
    if line:
        at = y(line[0])
        body += f'<line x1="0" x2="{W:.0f}" y1="{at:.1f}" y2="{at:.1f}" stroke="currentColor" stroke-width="1.5" stroke-dasharray="2 4"{_tip(line[1])}/>'
    return _svg(height, body + words, "; ".join(f"{b.label} {b.shown}" for b in items))


@dataclass(frozen=True)
class Series:
    name: str
    values: list[float | None]
    color: str
    dashed: bool = False


def trend(names: list[str], series: list[Series], show: Callable[[float], str], height: float = 270) -> str:
    """Lines over time. The legend sits above in the page; pointing at a year shows every value."""
    top, floor, right = 16.0, height - 28, W - 74
    high = max((v for s in series for v in s.values if v is not None), default=1) or 1

    def x(i: int) -> float:
        return 14 + (right - 14) * i / max(1, len(names) - 1)

    def y(v: float) -> float:
        return floor - max(v, 0) / high * (floor - top)

    body = "".join(
        f'<line x1="0" x2="{right + 8:.0f}" y1="{y(high * k):.1f}" y2="{y(high * k):.1f}" stroke="currentColor" stroke-opacity="{0.35 if k == 0 else 0.1}"/>'
        for k in (0, 0.5, 1)
    )
    ends = []
    for s in series:
        at = [(x(i), y(v)) for i, v in enumerate(s.values) if v is not None]
        if not at:
            continue
        dash = ' stroke-dasharray="6 5"' if s.dashed else ""
        body += f'<polyline points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in at)}" fill="none" stroke="{s.color}" stroke-width="2.5" stroke-linejoin="round"{dash}/>'
        body += f'<circle cx="{at[-1][0]:.1f}" cy="{at[-1][1]:.1f}" r="4.5" fill="{s.color}" stroke="var(--bg)" stroke-width="2"/>'
        if s.values[-1] is not None:
            ends.append((at[-1][1], show(s.values[-1])))
    last = -99.0
    for at, text in sorted(ends):
        last = max(at + 5, last + 17)
        body += _t(right + 12, last, text, 14, "start", 650)
    step = (right - 14) / max(1, len(names) - 1)
    for i, name in enumerate(names):
        body += _t(x(i), height - 6, name, 13, dim=True)
        tip = f"{name}: " + ", ".join(
            f"{s.name} {show(v)}" for s in series if i < len(s.values) and (v := s.values[i]) is not None
        )
        body += f'<g class="hair"{_tip(tip)}><rect x="{x(i) - step / 2:.1f}" y="0" width="{step:.1f}" height="{height:.0f}" fill="transparent"/><line x1="{x(i):.1f}" x2="{x(i):.1f}" y1="{top}" y2="{floor:.1f}" stroke="currentColor" stroke-opacity=".5"/></g>'
    return _svg(
        height,
        body,
        "; ".join(f"{s.name} ends at {show(s.values[-1])}" for s in series if s.values and s.values[-1] is not None),
    )


def curve(
    points: list[tuple[float, float]],
    hurdle: float,
    marks: list[tuple[float, float, str]],
    show_x: Callable[[float], str],
    height: float = 270,
) -> str:
    """Return against price. Above the dotted line the deal clears our bar."""
    top, floor, left = 22.0, height - 30, 34.0
    x0, x1 = points[0][0], points[-1][0]
    high = max(max(v for _, v in points), hurdle) * 1.05

    def x(v: float) -> float:
        return left + (v - x0) / (x1 - x0) * (W - left - 14)

    def y(v: float) -> float:
        return floor - v / high * (floor - top)

    line = " ".join(f"{x(a):.1f},{y(b):.1f}" for a, b in points)
    body = f'<line x1="{left}" x2="{W}" y1="{floor}" y2="{floor}" stroke="currentColor" stroke-opacity=".35"/>'
    body += f'<line x1="{left}" x2="{W}" y1="{y(hurdle):.1f}" y2="{y(hurdle):.1f}" stroke="currentColor" stroke-width="1.5" stroke-dasharray="2 4"/>'
    body += f'<polyline points="{line}" fill="none" stroke="var(--c2)" stroke-width="2.5"/>'
    for k in range(5):
        v = x0 + (x1 - x0) * k / 4
        body += _t(x(v), height - 8, show_x(v), 13, "start" if k == 0 else "end" if k == 4 else "middle", dim=True)
    for v in (0, high / 1.05):
        body += _t(left - 6, y(v) + 4, f"{v:.0f}x", 13, "end", dim=True)
    step = (W - left - 14) / max(1, len(points) - 1)
    for a, b in points:
        body += f'<rect x="{x(a) - step / 2:.1f}" y="0" width="{step:.1f}" height="{floor:.0f}" fill="transparent"{_tip(f"At {show_x(a)}: {b:.1f}x")}/>'
    for n, (a, b, text) in enumerate(marks):
        end = x(a) > W * 0.62
        body += f'<circle cx="{x(a):.1f}" cy="{y(b):.1f}" r="6" fill="var(--c2)" stroke="var(--bg)" stroke-width="2"{_tip(text)}/>'
        body += _t(x(a) + (-10 if end else 10), y(b) + (32 if n else -12), text, 14, "end" if end else "start", 650)
    return _svg(height, body, "Return at different prices. " + "; ".join(m[2] for m in marks))
