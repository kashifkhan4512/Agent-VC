"""Evaluates the Excel formulas this project writes, by reading the formula text itself.

Excel files need stored results to show numbers in viewers that do not calculate, and we need to prove that the
formulas agree with the Python model. Only the functions used by the workbook are supported; anything else fails.
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable
from typing import Any

from ..finance.deal_model import irr

Cells = dict[tuple[str, str], Any]
TOKEN = re.compile(
    r"""\s*(?:
    (?P<num>\d+\.?\d*(?:[eE][+-]?\d+)?) | (?P<str>"(?:[^"]|"")*") |
    (?P<ref>(?:'[^']+'!|[A-Za-z_][\w]*!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)(?![\w(]) |
    (?P<fn>[A-Z][A-Z0-9.]*)\( | (?P<bool>TRUE|FALSE) | (?P<op><=|>=|<>|[-+*/^&=<>(),%]))""",
    re.X,
)
OPS: dict[str, Callable] = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "^": operator.pow,
    "=": operator.eq,
    "<>": operator.ne,
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
    "&": lambda a, b: _text(a) + _text(b),
}
LEVELS = [{"=", "<>", "<", ">", "<=", ">="}, {"&"}, {"+", "-"}, {"*", "/"}, {"^"}]


class FormulaError(ValueError):
    """A formula could not be evaluated."""


def _text(v: Any) -> str:
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def col_number(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


def col_name(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


class Evaluator:
    """Lazy evaluator with a cache and circular-reference detection."""

    def __init__(self, cells: Cells) -> None:
        self.cells = cells
        self.done: dict[tuple[str, str], Any] = {}
        self.busy: set[tuple[str, str]] = set()

    def value(self, sheet: str, cell: str) -> Any:
        key = (sheet, cell)
        if key in self.done:
            return self.done[key]
        if key in self.busy:
            raise FormulaError(f"circular reference at {sheet}!{cell}")
        raw = self.cells.get(key)
        if isinstance(raw, str) and raw.startswith("="):
            self.busy.add(key)
            try:
                raw = _Parser(self, sheet, raw[1:]).run()
            except FormulaError:
                raise
            except Exception as exc:
                raise FormulaError(f"{sheet}!{cell} {self.cells[key]}: {exc}") from exc
            finally:
                self.busy.discard(key)
            if isinstance(raw, list):
                raise FormulaError(f"{sheet}!{cell} returns an array")
        self.done[key] = raw
        return raw


class _Parser:
    def __init__(self, ev: Evaluator, sheet: str, text: str) -> None:
        self.ev, self.sheet, self.tokens, pos = ev, sheet, [], 0
        while pos < len(text.rstrip()):
            m = TOKEN.match(text, pos)
            if not m:
                raise FormulaError(f"cannot read '{text[pos : pos + 20]}'")
            self.tokens.append((m.lastgroup, m[m.lastgroup or ""]))
            pos = m.end()
        self.i = 0

    def run(self) -> Any:
        out = self._level(0)
        if self.i != len(self.tokens):
            raise FormulaError("unexpected text at the end")
        return out

    def _peek(self) -> tuple[str | None, str]:
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, "")

    def _take(self, expected: str | None = None) -> str:
        kind, text = self._peek()
        if expected and text != expected:
            raise FormulaError(f"expected {expected}, found {text or 'end'}")
        self.i += 1
        return text

    def _level(self, n: int) -> Any:
        if n == len(LEVELS):
            return self._unary()
        left = self._level(n + 1)
        while self._peek()[0] == "op" and self._peek()[1] in LEVELS[n]:
            left = _apply(OPS[self._take()], left, self._level(n + 1))
        return left

    def _unary(self) -> Any:
        if self._peek() == ("op", "-"):
            self._take()
            return _apply(operator.mul, self._unary(), -1)
        value = self._atom()
        while self._peek() == ("op", "%"):
            self._take()
            value = _apply(operator.truediv, value, 100)
        return value

    def _atom(self) -> Any:
        kind, text = self._peek()
        self.i += 1
        if kind == "num":
            return float(text)
        if kind == "str":
            return text[1:-1].replace('""', '"')
        if kind == "bool":
            return text == "TRUE"
        if kind == "ref":
            return self._ref(text)
        if kind == "op" and text == "(":
            value = self._level(0)
            self._take(")")
            return value
        if kind == "fn":
            return self._call(text)
        raise FormulaError(f"unexpected {text or 'end'}")

    def _ref(self, text: str) -> Any:
        sheet = self.sheet
        if "!" in text:
            sheet, text = text.rsplit("!", 1)
            sheet = sheet.strip("'")
        text = text.replace("$", "")
        if ":" not in text:
            value = self.ev.value(sheet, text)
            return 0.0 if value is None else value
        (c1, r1), (c2, r2) = (re.match(r"([A-Z]+)(\d+)", p).groups() for p in text.split(":"))  # type: ignore[union-attr]
        return [
            self.ev.value(sheet, f"{col_name(c)}{r}")
            for r in range(int(r1), int(r2) + 1)
            for c in range(col_number(c1), col_number(c2) + 1)
        ]

    def _call(self, name: str) -> Any:
        if name in {"IF", "IFERROR", "CHOOSE"}:
            return self._lazy(name)
        args = []
        while self._peek() != ("op", ")"):
            args.append(self._level(0))
            if self._peek() == ("op", ","):
                self._take()
        self._take(")")
        if name not in FUNCTIONS:
            raise FormulaError(f"{name} is not supported")
        return FUNCTIONS[name](*args)

    def _skip(self) -> None:
        depth = 0
        while True:
            kind, text = self._peek()
            if kind is None:
                raise FormulaError("missing )")
            if depth == 0 and text in {",", ")"} and kind == "op":
                return
            depth += (kind == "fn" or text == "(") - (text == ")" and kind == "op")
            self.i += 1

    def _lazy(self, name: str) -> Any:
        """Evaluate only the branch that is used, as Excel does."""
        if name == "IFERROR":
            start = self.i
            try:
                result, failed = self._level(0), False
            except (ZeroDivisionError, FormulaError):
                self.i, failed, result = start, True, None
                self._skip()
            self._take(",")
            if failed:
                result = self._level(0)
            else:
                self._skip()
            self._take(")")
            return result
        pick = self._level(0)
        index = (1 if pick else 2) if name == "IF" else int(pick)
        result, n = False, 0
        while self._peek() == ("op", ","):
            self._take()
            n += 1
            if n == index:
                result = self._level(0)
            else:
                self._skip()
        self._take(")")
        if name == "CHOOSE" and not 1 <= index <= n:
            raise FormulaError("CHOOSE index out of range")
        return result


def _apply(fn: Callable, a: Any, b: Any) -> Any:
    if isinstance(a, list) or isinstance(b, list):
        size = len(a) if isinstance(a, list) else len(b)
        left = a if isinstance(a, list) else [a] * size
        right = b if isinstance(b, list) else [b] * size
        return [
            _apply(fn, x if x is not None else 0.0, y if y is not None else 0.0)
            for x, y in zip(left, right, strict=True)
        ]
    return fn(a, b)


def _numbers(args: tuple) -> list[float]:
    flat = [v for a in args for v in (a if isinstance(a, list) else [a])]
    return [float(v) for v in flat if isinstance(v, int | float) and not isinstance(v, bool)]


def _all(*args: Any) -> bool:
    return all(bool(v) for a in args for v in (a if isinstance(a, list) else [a]) if v is not None)


def _sumproduct(*args: list) -> float:
    total = 0.0
    for group in zip(*args, strict=True):
        part = 1.0
        for v in group:
            part *= float(v or 0)
        total += part
    return total


def _irr(flows: list) -> float:
    result = irr([float(v or 0) for v in flows])
    if result is None:
        raise FormulaError("#NUM! no IRR")
    return result


FUNCTIONS: dict[str, Callable] = {
    "SUM": lambda *a: sum(_numbers(a)),
    "MIN": lambda *a: min(_numbers(a)),
    "MAX": lambda *a: max(_numbers(a)),
    "ABS": abs,
    "AND": _all,
    "NOT": lambda v: not v,
    "SUMPRODUCT": _sumproduct,
    "IRR": _irr,
    "ROUND": lambda v, n: round(v + 1e-12, int(n)),
    "INDEX": lambda v, n: v[int(n) - 1],
    "COUNTBLANK": lambda v: sum(x is None or x == "" for x in v),
    "COUNT": lambda *a: len(_numbers(a)),
}
