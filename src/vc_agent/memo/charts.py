"""Small SVG charts for the browser. Text uses the page font and colours come from the page theme."""

from __future__ import annotations

import html

SHADES = ("var(--c1,#8a93b0)", "var(--c2,#1240e0)", "var(--c3,#0a7e8c)")


def _label(v: float, suffix: str) -> str:
    return f"{v:,.1f}{suffix}" if abs(v) < 100 else f"{v:,.0f}{suffix}"


def _svg(w: float, h: float, body: str, name: str) -> str:
    return f'<svg viewBox="0 0 {w:.0f} {h:.0f}" role="img" aria-label="{html.escape(name)}" style="width:100%;height:100%;display:block">{body}</svg>'


def _text(
    x: float,
    y: float,
    value: str,
    size: int = 15,
    anchor: str = "middle",
    weight: int = 400,
    color: str = "currentColor",
) -> str:
    return f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}" fill="{color}">{html.escape(value)}</text>'


def columns(names: list[str], series: list[tuple[str, list[float]]], ratio: float = 1.4, suffix: str = "") -> str:
    w, h = 560.0, 560 / ratio
    values = series[0][1]
    top, floor = max([*values, 0.001]), h - 32
    step = w / len(names)
    body = ""
    for i, (name, v) in enumerate(zip(names, values, strict=True)):
        size = max(0.0, v) / top * (floor - 34)
        body += f'<rect x="{i * step + step * 0.2:.1f}" y="{floor - size:.1f}" width="{step * 0.6:.1f}" height="{size:.1f}" fill="{SHADES[1]}"/>'
        body += _text((i + 0.5) * step, floor - size - 9, _label(v, suffix), 18, weight=600) + _text(
            (i + 0.5) * step, h - 9, name
        )
    body += f'<line x1="0" x2="{w}" y1="{floor}" y2="{floor}" stroke="currentColor" stroke-opacity=".35"/>'
    return _svg(
        w,
        h,
        body,
        f"{series[0][0]}: " + ", ".join(f"{n} {_label(v, suffix)}" for n, v in zip(names, values, strict=True)),
    )


def bar_series(points: list[tuple[str, float, bool]], unit: str | None) -> str:
    """Revenue by year. Forecast years are outlined, so a plan never looks like a result."""
    w, h, floor = 620.0, 250.0, 218.0
    top = max(v for _, v, _ in points) or 1
    step = w / len(points)
    wide = min(step * 0.62, 62)
    suffix = {"INR_CR": " Cr", "USD_M": "M"}.get(unit or "", "")
    body = ""
    for i, (name, v, plan) in enumerate(points):
        size, x = max(v, 0) / top * (floor - 34), (i + 0.5) * step
        look = (
            f'fill="none" stroke="{SHADES[1]}" stroke-width="2" stroke-dasharray="5 4"'
            if plan
            else f'fill="{SHADES[1]}"'
        )
        body += f'<rect x="{x - wide / 2:.1f}" y="{floor - size:.1f}" width="{wide:.1f}" height="{size:.1f}" {look}/>'
        body += _text(x, floor - size - 8, ("$" if unit == "USD_M" else "") + _label(v, suffix), 14, weight=600)
        body += _text(x, h - 9, name.replace("FY20", "FY"), 14)
    body += f'<line x1="0" x2="{w}" y1="{floor}" y2="{floor}" stroke="currentColor" stroke-opacity=".35"/>'
    return _svg(w, h, body, ", ".join(f"{n} {_label(v, suffix)}{' planned' if plan else ''}" for n, v, plan in points))


def lines(names: list[str], series: list[tuple[str, list[float]]], ratio: float = 1.6, suffix: str = "") -> str:
    w, h = 640.0, 640 / ratio
    left, right, floor = 8.0, w - 118, h - 32
    top = max(v for _, vs in series for v in vs) or 1
    x = lambda i: left + 16 + (right - left - 16) * i / (len(names) - 1)  # noqa: E731
    y = lambda v: floor - max(v, 0) / top * (floor - 22)  # noqa: E731
    body = f'<line x1="{left}" x2="{right}" y1="{floor}" y2="{floor}" stroke="currentColor" stroke-opacity=".35"/>'
    for i, name in enumerate(names):
        body += _text(x(i), h - 9, name.replace("Year ", "Y"), 14)
    ends = sorted(((y(vs[-1]), n, vs[-1], c) for (n, vs), c in zip(series, SHADES, strict=False)), reverse=True)
    last = h
    for (_, vs), color in zip(series, SHADES, strict=False):
        points = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vs))
        body += f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="3.5" stroke-linejoin="round"/><circle cx="{x(len(vs) - 1):.1f}" cy="{y(vs[-1]):.1f}" r="5" fill="{color}"/>'
    for at, n, v, color in ends:  # keep end labels apart
        at = min(at + 5, last - 19)
        last = at
        body += _text(right + 10, at, f"{n} {_label(v, suffix)}", 15, "start", 600, color)
    return _svg(w, h, body, "; ".join(f"{n} ends at {_label(vs[-1], suffix)}" for n, vs in series))


def spark(values: list[float], plan: list[float] | None = None) -> str:
    """A tiny trend line, with the plan dashed behind it."""
    everything = values + (plan or [])
    low, high = min(everything), max(everything)
    span = (high - low) or 1

    def path(vs):
        return " ".join(
            f"{4 + 112 * i / max(1, len(vs) - 1):.1f},{30 - (v - low) / span * 24:.1f}" for i, v in enumerate(vs)
        )  # noqa: E731

    body = (
        f'<polyline points="{path(plan)}" fill="none" stroke="currentColor" stroke-opacity=".5" stroke-width="1.5" stroke-dasharray="4 3"/>'
        if plan
        else ""
    )
    body += f'<polyline points="{path(values)}" fill="none" stroke="{SHADES[1]}" stroke-width="2.5"/>'
    return f'<svg viewBox="0 0 120 34" class="spark" role="img" aria-label="From {values[0]:g} to {values[-1]:g}">{body}</svg>'
