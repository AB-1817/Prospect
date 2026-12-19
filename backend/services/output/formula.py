"""A Decimal evaluator for the formulas this system writes.

The reconciler's job is to prove that the formula text in a released
workbook computes the number Python computed. Comparing a cached value
against a Python value proves nothing -- it only shows the same number was
written twice. So the formula itself is parsed and evaluated here, in
Decimal, against the workbook's own cells.

The grammar covers exactly what the generators emit and nothing more. An
unsupported construct raises rather than guessing, because a reconciler that
silently skips what it does not understand is worse than no reconciler: it
reports success over the cells it could not check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Callable

PRECISION = 28


class FormulaError(ValueError):
    """The formula is outside the supported grammar, or cannot be resolved."""


class CircularReference(FormulaError):
    pass


# ------------------------------------------------------------------ tokens

_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<sheetref>'[^']+'!\$?[A-Z]{1,3}\$?[0-9]{1,7}(?::\$?[A-Z]{1,3}\$?[0-9]{1,7})?)
  | (?P<bareref>[A-Za-z_][A-Za-z0-9_.]*!\$?[A-Z]{1,3}\$?[0-9]{1,7}(?::\$?[A-Z]{1,3}\$?[0-9]{1,7})?)
  | (?P<func>[A-Z][A-Z0-9.]*\s*\()
  | (?P<range>\$?[A-Z]{1,3}\$?[0-9]{1,7}:\$?[A-Z]{1,3}\$?[0-9]{1,7})
  | (?P<ref>\$?[A-Z]{1,3}\$?[0-9]{1,7})
  | (?P<number>[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?)
  | (?P<op>[-+*/^(),%])
    """,
    re.VERBOSE,
)


@dataclass
class Token:
    kind: str
    text: str


def tokenise(src: str) -> list[Token]:
    out: list[Token] = []
    pos = 0
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        if m is None:
            raise FormulaError(f"cannot read {src[pos:pos + 12]!r} in {src!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        text = m.group()
        if kind == "func":
            text = text[:-1].strip()          # drop the opening bracket
        out.append(Token(kind, text))
    return out


# ------------------------------------------------------------------ parser

_A1 = re.compile(r"^\$?([A-Z]{1,3})\$?([0-9]{1,7})$")


def split_ref(ref: str) -> tuple[str | None, str]:
    """'IPO Summary'!$B$5 -> ("IPO Summary", "B5")."""
    sheet = None
    if "!" in ref:
        sheet, ref = ref.split("!", 1)
        sheet = sheet.strip("'")
    return sheet, ref.replace("$", "")


def _col_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_name(index: int) -> str:
    name = ""
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


def expand_range(ref: str) -> list[str]:
    """A1:B3 -> every cell in the rectangle, row by row."""
    start, end = ref.replace("$", "").split(":")
    a, b = _A1.match(start), _A1.match(end)
    if not a or not b:
        raise FormulaError(f"{ref!r} is not a range this evaluator understands")
    c1, r1 = _col_index(a.group(1)), int(a.group(2))
    c2, r2 = _col_index(b.group(1)), int(b.group(2))
    return [f"{_col_name(c)}{r}"
            for r in range(min(r1, r2), max(r1, r2) + 1)
            for c in range(min(c1, c2), max(c1, c2) + 1)]


#: name -> (minimum arguments, implementation over a flat list of Decimals)
FUNCTIONS: dict[str, tuple[int, Callable[[list[Decimal]], Decimal]]] = {
    "SUM": (1, lambda a: sum(a, Decimal(0))),
    "MIN": (1, lambda a: min(a)),
    "MAX": (1, lambda a: max(a)),
    "ABS": (1, lambda a: abs(a[0])),
    "ROUND": (2, lambda a: _round(a[0], a[1], "HALF_UP")),
    "ROUNDDOWN": (2, lambda a: _round(a[0], a[1], "DOWN")),
    "ROUNDUP": (2, lambda a: _round(a[0], a[1], "UP")),
}


def _round(value: Decimal, places: Decimal, mode: str) -> Decimal:
    q = Decimal(1).scaleb(-int(places))
    return value.quantize(q, rounding={"HALF_UP": "ROUND_HALF_UP",
                                       "DOWN": "ROUND_DOWN",
                                       "UP": "ROUND_UP"}[mode])


class Evaluator:
    """Evaluates one formula against a resolver that returns cell values."""

    def __init__(self, resolve: Callable[[str | None, str], Decimal],
                 default_sheet: str | None = None):
        self._resolve = resolve
        self.default_sheet = default_sheet
        self.referenced: list[tuple[str | None, str]] = []

    # -- public ---------------------------------------------------------
    def evaluate(self, formula: str, sheet: str | None = None) -> Decimal:
        self.default_sheet = sheet or self.default_sheet
        src = formula.lstrip()
        if src.startswith("="):
            src = src[1:]
        # Analysts write "=+B3"; the leading plus is noise, not an operator.
        self.tokens = tokenise(src)
        self.pos = 0
        with localcontext() as ctx:
            ctx.prec = PRECISION
            value = self._expr()
            if self.pos != len(self.tokens):
                raise FormulaError(
                    f"unexpected {self.tokens[self.pos].text!r} in {formula!r}")
            return value

    # -- grammar ---------------------------------------------------------
    def _peek(self) -> Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _take(self, text: str) -> bool:
        t = self._peek()
        if t is not None and t.kind == "op" and t.text == text:
            self.pos += 1
            return True
        return False

    def _expr(self) -> Decimal:
        value = self._term()
        while True:
            if self._take("+"):
                value += self._term()
            elif self._take("-"):
                value -= self._term()
            else:
                return value

    def _term(self) -> Decimal:
        value = self._power()
        while True:
            if self._take("*"):
                value *= self._power()
            elif self._take("/"):
                divisor = self._power()
                if divisor == 0:
                    raise FormulaError("division by zero in the workbook")
                value /= divisor
            else:
                return value

    def _power(self) -> Decimal:
        base = self._unary()
        if self._take("^"):
            return base ** self._power()
        return base

    def _unary(self) -> Decimal:
        if self._take("-"):
            return -self._unary()
        if self._take("+"):
            return self._unary()
        return self._postfix()

    def _postfix(self) -> Decimal:
        value = self._primary()
        while self._take("%"):
            value /= Decimal(100)
        return value

    def _primary(self) -> Decimal:
        t = self._peek()
        if t is None:
            raise FormulaError("the formula ends where a value was expected")
        if t.kind == "op" and t.text == "(":
            self.pos += 1
            value = self._expr()
            if not self._take(")"):
                raise FormulaError("a bracket is not closed")
            return value
        if t.kind == "number":
            self.pos += 1
            return Decimal(t.text)
        if t.kind == "func":
            return self._call(t.text)
        if t.kind in {"ref", "range", "sheetref", "bareref"}:
            self.pos += 1
            return self._lookup_sum(t.text) if ":" in t.text else self._lookup(t.text)
        raise FormulaError(f"{t.text!r} cannot appear here")

    def _call(self, name: str) -> Decimal:
        if name not in FUNCTIONS:
            raise FormulaError(
                f"{name}() is not in the supported grammar; the reconciler "
                f"will not approve a formula it cannot verify")
        self.pos += 1                      # the function token
        args: list[Decimal] = []
        if not self._take(")"):
            while True:
                t = self._peek()
                if t is not None and t.kind in {"range", "sheetref", "bareref"} and ":" in t.text:
                    self.pos += 1
                    args.extend(self._lookup_each(t.text))
                else:
                    args.append(self._expr())
                if self._take(","):
                    continue
                if self._take(")"):
                    break
                raise FormulaError(f"{name}(...) is not closed properly")
        arity, fn = FUNCTIONS[name]
        if len(args) < arity:
            raise FormulaError(f"{name}() needs at least {arity} argument(s)")
        return fn(args)

    # -- references -------------------------------------------------------
    def _lookup(self, ref: str) -> Decimal:
        sheet, cell = split_ref(ref)
        sheet = sheet or self.default_sheet
        self.referenced.append((sheet, cell))
        return self._resolve(sheet, cell)

    def _lookup_each(self, ref: str) -> list[Decimal]:
        sheet, body = split_ref(ref)
        sheet = sheet or self.default_sheet
        out = []
        for cell in expand_range(body):
            self.referenced.append((sheet, cell))
            out.append(self._resolve(sheet, cell))
        return out

    def _lookup_sum(self, ref: str) -> Decimal:
        return sum(self._lookup_each(ref), Decimal(0))
