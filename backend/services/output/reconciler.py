"""Python against Excel.

A generator that writes a number and also writes the same number into a
manifest has proved nothing: it has written the number twice. What matters
is whether the *formula text* in the released file computes what the Python
engine computed. A wrong cell reference, a constant off by a factor of ten,
a divisor pointing at the row above -- none of those show up in a value
check, and all of them show up here.

So the reconciler opens the saved file, reads the formulas as they were
written, evaluates each one in Decimal against the workbook's own cells, and
compares the result with the engine's figure.

Three outcomes, and only one of them releases the file:

    reconciled      every formula re-derived and matched
    divergent       at least one formula computes a different number
    unverifiable    at least one formula is outside the evaluator's grammar

The third is a failure, not a pass with a caveat. A reconciler that skips
what it cannot parse reports success over the cells it never checked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import load_workbook

from backend.services.output.excel_gen import CellCheck
from backend.services.output.formula import Evaluator, FormulaError, split_ref

#: A text cell may only be a plain reference to one other cell.
_SINGLE_REF = __import__("re").compile(
    r"(?:'[^']+'!|[A-Za-z_][A-Za-z0-9_.]*!)?\$?[A-Z]{1,3}\$?[0-9]{1,7}")

#: Comparison tolerance. Zero, deliberately.
#:
#: Both sides compute in Decimal from the same inputs, so an exact match is
#: not an aspiration, it is the expected outcome. Allowing a tolerance here
#: would hide the only class of fault this check exists to catch.
TOLERANCE = Decimal(0)

#: How deep a chain of formula-referencing-formula may go before we call it
#: a loop. Workbooks this system writes are two or three deep.
MAX_DEPTH = 32


@dataclass
class Divergence:
    sheet: str
    cell: str
    label: str
    formula: str
    expected: Decimal | str
    computed: Decimal | str | None
    reason: str

    def to_dict(self) -> dict:
        return {"sheet": self.sheet, "cell": self.cell, "label": self.label,
                "formula": self.formula, "expected": str(self.expected),
                "computed": str(self.computed) if self.computed is not None else None,
                "reason": self.reason}

    def __str__(self) -> str:
        return (f"{self.sheet}!{self.cell} ({self.label}): {self.reason}\n"
                f"    formula  {self.formula}\n"
                f"    expected {self.expected}\n"
                f"    computed {self.computed}")


@dataclass
class ReconcileReport:
    path: str
    checked: int = 0
    matched: int = 0
    divergences: list[Divergence] = field(default_factory=list)
    unverifiable: list[Divergence] = field(default_factory=list)
    unchecked_formulas: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (not self.divergences and not self.unverifiable
                and not self.unchecked_formulas and self.checked > 0)

    @property
    def status(self) -> str:
        if self.ok:
            return "reconciled"
        if self.divergences:
            return "divergent"
        if self.unverifiable or self.unchecked_formulas:
            return "unverifiable"
        return "empty"

    def summary(self) -> str:
        if self.ok:
            return (f"{self.matched} of {self.checked} formulas re-derived in "
                    f"Python and matched exactly")
        parts = []
        if self.divergences:
            parts.append(f"{len(self.divergences)} formula(s) compute a "
                         f"different number")
        if self.unverifiable:
            parts.append(f"{len(self.unverifiable)} formula(s) could not be "
                         f"evaluated")
        if self.unchecked_formulas:
            parts.append(f"{len(self.unchecked_formulas)} formula(s) in the file "
                         f"are not covered by the manifest")
        if self.checked == 0:
            parts.append("no formula was checked at all")
        return "; ".join(parts)

    def to_dict(self) -> dict:
        return {
            "path": self.path, "status": self.status, "ok": self.ok,
            "checked": self.checked, "matched": self.matched,
            "summary": self.summary(),
            "divergences": [d.to_dict() for d in self.divergences],
            "unverifiable": [d.to_dict() for d in self.unverifiable],
            "unchecked_formulas": list(self.unchecked_formulas),
        }


class NotReconciled(RuntimeError):
    """The workbook did not reconcile, so it is not released."""

    def __init__(self, report: ReconcileReport):
        super().__init__(f"{report.path}: {report.summary()}")
        self.report = report


class _Book:
    """A workbook, read as cells of Decimals and formulas."""

    def __init__(self, path: str | Path):
        self.wb = load_workbook(path, data_only=False)
        self._stack: list[tuple[str, str]] = []

    def formulas(self) -> list[tuple[str, str, str]]:
        """Every formula in the file, as (sheet, cell, text)."""
        out = []
        for ws in self.wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        out.append((ws.title, cell.coordinate, cell.value))
        return out

    def resolve(self, sheet: str | None, cell: str) -> Decimal:
        """The value of one cell, evaluating it first if it is a formula."""
        if sheet is None:
            raise FormulaError(f"{cell} has no sheet to resolve against")
        if sheet not in self.wb.sheetnames:
            raise FormulaError(f"the workbook has no sheet named {sheet!r}")
        key = (sheet, cell)
        if key in self._stack:
            trail = " -> ".join(f"{s}!{c}" for s, c in self._stack + [key])
            raise FormulaError(f"circular reference: {trail}")
        if len(self._stack) > MAX_DEPTH:
            raise FormulaError("formula chain is deeper than this evaluator allows")

        value = self.wb[sheet][cell].value
        if value is None:
            return Decimal(0)                 # Excel reads a blank cell as zero
        if isinstance(value, str) and value.startswith("="):
            self._stack.append(key)
            try:
                return Evaluator(self.resolve, sheet).evaluate(value, sheet)
            finally:
                self._stack.pop()
        if isinstance(value, str):
            raise FormulaError(f"{sheet}!{cell} holds text, not a number: "
                               f"{value[:60]!r}")
        try:
            return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
        except (InvalidOperation, TypeError) as exc:
            raise FormulaError(f"{sheet}!{cell} holds {value!r}") from exc

    def passthrough(self, sheet: str, cell: str) -> str:
        """Follow a text reference to the word it carries across."""
        formula = self.wb[sheet][cell].value
        if not (isinstance(formula, str) and formula.startswith("=")):
            raise FormulaError(f"{sheet}!{cell} is not a formula")
        body = formula[1:].strip()
        if not _SINGLE_REF.fullmatch(body):
            raise FormulaError(
                f"{sheet}!{cell} is a text cell, so it must be a plain "
                f"reference to one cell; it is {body!r}")
        ref_sheet, ref_cell = split_ref(body)
        value = self.wb[ref_sheet or sheet][ref_cell].value
        return "" if value is None else str(value)

    def evaluate(self, sheet: str, cell: str) -> Decimal:
        formula = self.wb[sheet][cell].value
        if not (isinstance(formula, str) and formula.startswith("=")):
            raise FormulaError(f"{sheet}!{cell} is not a formula; the manifest "
                               f"expected one")
        self._stack = [(sheet, cell)]
        try:
            return Evaluator(self.resolve, sheet).evaluate(formula, sheet)
        finally:
            self._stack = []


def reconcile(path: str | Path, manifest: list[CellCheck],
              *, tolerance: Decimal = TOLERANCE) -> ReconcileReport:
    """Re-derive every manifest formula from the saved file."""
    report = ReconcileReport(path=str(path))
    book = _Book(path)

    claimed = {(c.sheet, c.cell) for c in manifest}

    for check in manifest:
        report.checked += 1
        formula = book.wb[check.sheet][check.cell].value
        formula = formula if isinstance(formula, str) else ""
        try:
            computed = (book.passthrough(check.sheet, check.cell)
                        if check.kind == "text"
                        else book.evaluate(check.sheet, check.cell))
        except FormulaError as exc:
            report.unverifiable.append(Divergence(
                check.sheet, check.cell, check.label, formula or check.formula,
                check.expected, None, str(exc)))
            continue

        if check.kind == "text":
            if str(computed) == str(check.expected):
                report.matched += 1
                continue
            report.divergences.append(Divergence(
                check.sheet, check.cell, check.label, formula, check.expected,
                computed,
                f"the workbook carries {computed!r}, the appraisal holds "
                f"{check.expected!r}"))
            continue

        if abs(computed - check.expected) <= tolerance:
            report.matched += 1
            continue

        report.divergences.append(Divergence(
            check.sheet, check.cell, check.label, formula, check.expected,
            computed,
            f"the workbook computes {computed}, the engine computed "
            f"{check.expected}"))

    # A formula the manifest never mentioned has never been verified. It is
    # not an error in the workbook, but it is a hole in this report, and the
    # report must say so rather than quietly cover less than it claims.
    for sheet, cell, text in book.formulas():
        if (sheet, cell) not in claimed:
            report.unchecked_formulas.append(f"{sheet}!{cell} {text}")

    return report


def require(path: str | Path, manifest: list[CellCheck],
            *, tolerance: Decimal = TOLERANCE) -> ReconcileReport:
    """Reconcile, or refuse. Used on the release path."""
    report = reconcile(path, manifest, tolerance=tolerance)
    if not report.ok:
        raise NotReconciled(report)
    return report
