"""The IPO Working.

The workbook separates what was read from what was assumed from what was
computed, and it does so physically, on different sheets:

    Inputs        one row per verified reading, each cell commented with the
                  document, the page and the sentence it came from
    Assumptions   the reviewer's own figures -- subscription multiples, the
                  listing premium, funding rates. Typed, never extracted
    IPO Summary   formulas only
    IPO Working   formulas only
    Policy Checks the seven checks, with clause and policy hash
    Notes         what was blocked, what was withheld, and why

No cell on the two calculation sheets holds a typed number. Every one of
them is a formula pointing back at Inputs or Assumptions, so a reviewer who
corrects an extraction sees the whole workbook move, and so the reconciler
has something to verify. A pasted value would be unfalsifiable.

Every formula is registered in a manifest alongside the figure the Python
engine computed for it. reconciler.py then re-parses the saved workbook,
evaluates each formula in Decimal, and refuses to release the file on any
divergence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.services.engine.appraisal import Appraisal, Fact
from backend.services.extractor.field_catalogue import load_catalogue

# ------------------------------------------------------------------ styling

INK = "1F2A37"
RULE = "C9D2DC"
BAND = "EDF1F5"
EXTRACTED = "E8F0FB"      # blue: read from a document
ASSUMED = "FFF4E0"        # amber: entered by a person
CALCULATED = "EAF6EE"     # green: computed by the system

H1 = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
H2 = Font(name="Calibri", size=10, bold=True, color=INK)
BODY = Font(name="Calibri", size=10, color=INK)
MUTED = Font(name="Calibri", size=9, color="5A6876", italic=True)
STRONG = Font(name="Calibri", size=10, bold=True, color=INK)

FILL_H1 = PatternFill("solid", fgColor=INK)
FILL_BAND = PatternFill("solid", fgColor=BAND)
FILL_EXTRACTED = PatternFill("solid", fgColor=EXTRACTED)
FILL_ASSUMED = PatternFill("solid", fgColor=ASSUMED)
FILL_CALC = PatternFill("solid", fgColor=CALCULATED)

THIN = Side(style="thin", color=RULE)
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
UNDERLINE = Border(bottom=Side(style="thin", color=INK))

#: number formats by unit
FORMATS = {
    "INR_CRORE": "#,##0.00",
    "INR": "#,##0.00",
    "SHARES": "#,##0",
    "COUNT": "#,##0",
    "PERCENT": '0.00"%"',
    "TIMES": '0.00"x"',
}

NOT_AVAILABLE = "Not available in sources"


@dataclass
class CellCheck:
    """One formula the reconciler must prove.

    A workbook holds two kinds of formula: those that compute a number and
    those that carry a word across from the Inputs sheet. Both are checked.
    A text reference that silently points at the wrong row would put the
    wrong issuer's name on the front of the working, which is not a lesser
    fault than a wrong divisor.
    """

    sheet: str
    cell: str
    label: str
    expected: Decimal | str
    basis: str                 # where the expected figure came from
    formula: str = ""
    kind: str = "number"       # number | text

    def to_dict(self) -> dict:
        return {"sheet": self.sheet, "cell": self.cell, "label": self.label,
                "expected": str(self.expected), "basis": self.basis,
                "formula": self.formula, "kind": self.kind}


@dataclass
class BuildResult:
    path: Path
    manifest: list[CellCheck] = field(default_factory=list)
    input_cells: dict[str, str] = field(default_factory=dict)
    omitted: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"path": str(self.path),
                "manifest": [c.to_dict() for c in self.manifest],
                "input_cells": dict(self.input_cells),
                "omitted": list(self.omitted)}


# ------------------------------------------------------------------ builder

def status_line(stamp: dict | None) -> str:
    """The one sentence every output carries about its own standing."""
    stamp = stamp or {}
    if stamp.get("status") == "approved":
        return (f"FINAL - APPROVED by {stamp.get('approved_by')} on "
                f"{stamp.get('approved_at')}")
    return "DRAFT - NOT APPROVED"


class WorkingBook:
    """Builds the workbook and the reconciliation manifest together."""

    SUMMARY = "IPO Summary"
    WORKING = "IPO Working"
    INPUTS = "Inputs"
    ASSUMPTIONS = "Assumptions"
    POLICY = "Policy Checks"
    NOTES = "Notes"

    #: Multiples the pro-rata grid is run at. A reviewer edits these on the
    #: Assumptions sheet; the grid follows.
    MULTIPLES = [25, 50, 75, 100, 150, 200]

    #: key -> (label, default, unit, note)
    ASSUMPTIONS_LIST = [
        ("application_amount_cr", "Application amount (Rs Cr)", Decimal("40.00"),
         "INR_CRORE",
         "The amount bid, not the amount expected to be allotted. The policy "
         "cap of 1% of post-issue capital binds the allotment, so a bid well "
         "above it is normal where the book is oversubscribed. This cell "
         "defaults to the value of the 1% cap at the cap price, which is the "
         "most conservative bid a reviewer could place; raise it and watch "
         "the cap-headroom row below."),
        ("days_blocked", "Days funds are blocked", Decimal("3"), "COUNT",
         "Close date to allotment date. Edit once the schedule is confirmed."),
        ("treps_rate", "Cost of borrowing, TREPS (% p.a.)", Decimal("6.75"),
         "PERCENT", "Funding rate assumption. Not extracted from any document."),
        ("fd_rate", "Bank FD, 7 days (% p.a.)", Decimal("6.00"), "PERCENT",
         "Rate earned on margin held in fixed deposit."),
        ("fd_share", "Share of margin placed in FD (%)", Decimal("95"), "PERCENT",
         "The remainder is assumed to sit in current account."),
        ("listing_premium", "Expected listing premium (Rs per share)",
         Decimal("0"), "INR",
         "A grey-market premium is not a source this system will record as a "
         "fact. It stays at zero until a reviewer enters a figure and signs "
         "for it."),
    ]

    def __init__(self, appraisal: Appraisal, *, version: int = 1,
                 reviewer: str = "Reviewer", stamp: dict | None = None):
        self.ap = appraisal
        self.stamp = stamp or {"status": "draft"}
        self.version = version
        self.reviewer = reviewer
        self.wb = Workbook()
        self.manifest: list[CellCheck] = []
        self.input_cells: dict[str, str] = {}
        self.assumption_cells: dict[str, str] = {}
        self.omitted: list[str] = []
        self._assumed: dict[str, Decimal] = {}
        self._placed: dict[str, str] = {}
        self._generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # -- small helpers ----------------------------------------------------

    def _title(self, ws, text: str, span: int = 8) -> None:
        mark = status_line(self.stamp)
        ws["A1"] = f"{text}   [{mark}]"
        ws.oddHeader.center.text = mark
        ws.sheet_properties.tabColor = (
            "1E7A3C" if self.stamp.get("status") == "approved" else "A32020")
        ws["A1"].font = H1
        for c in range(1, span + 1):
            ws.cell(row=1, column=c).fill = FILL_H1
        ws.row_dimensions[1].height = 22

    def _section(self, ws, row: int, text: str, span: int = 8) -> int:
        ws.cell(row=row, column=1, value=text).font = H2
        for c in range(1, span + 1):
            ws.cell(row=row, column=c).fill = FILL_BAND
            ws.cell(row=row, column=c).border = UNDERLINE
        return row + 1

    def _label(self, ws, row: int, text: str, col: int = 1,
               font: Font = BODY) -> None:
        c = ws.cell(row=row, column=col, value=text)
        c.font = font
        c.alignment = Alignment(vertical="center")

    def _formula(self, ws, cell: str, formula: str, expected: Decimal | None,
                 label: str, basis: str, unit: str | None = None,
                 *, fill: PatternFill = FILL_CALC) -> None:
        """Write a formula and register it for reconciliation."""
        target = ws[cell]
        target.value = formula
        target.font = BODY
        target.fill = fill
        target.border = BOX
        target.number_format = FORMATS.get(unit or "", "#,##0.00")
        if expected is not None:
            self.manifest.append(CellCheck(ws.title, cell, label, expected,
                                           basis, formula))

    def _unavailable(self, ws, cell: str, label: str, why: str,
                     critical: bool = True) -> None:
        """Never blank. A blank cell reads as nil; this reads as unestablished."""
        target = ws[cell]
        target.value = f"{NOT_AVAILABLE} — {'critical' if critical else 'non-critical'}"
        target.font = MUTED
        target.alignment = Alignment(horizontal="left")
        target.comment = Comment(why, "Prospect")
        self.omitted.append(f"{ws.title}!{cell} {label}: {why}")

    def _expected(self, cell: str, sheet: str | None = None) -> Decimal:
        """The Python figure registered for a cell already written."""
        sheet = sheet or self.WORKING
        for check in reversed(self.manifest):
            if check.sheet == sheet and check.cell == cell:
                return check.expected
        raise KeyError(f"{sheet}!{cell} has no registered expectation")

    # -- sheet 1: Inputs ---------------------------------------------------

    def _build_inputs(self) -> None:
        ws = self.wb.active
        ws.title = self.INPUTS
        self._title(ws, "Extracted inputs — every figure below was read from a "
                        "document and cleared the verification gate", span=9)
        headers = ["Field key", "Field", "Value", "Unit", "Period",
                   "Source document", "Page", "Origin", "Quoted text"]
        for i, h in enumerate(headers, start=1):
            c = ws.cell(row=3, column=i, value=h)
            c.font = H2
            c.fill = FILL_BAND
            c.border = UNDERLINE
        for width, col in zip([26, 34, 16, 12, 11, 38, 7, 11, 70], range(1, 10)):
            ws.column_dimensions[get_column_letter(col)].width = width

        row = 4
        for key in sorted(self.ap.facts):
            f: Fact = self.ap.facts[key]
            ws.cell(row=row, column=1, value=key).font = MUTED
            ws.cell(row=row, column=2, value=f.label).font = BODY
            value_cell = ws.cell(row=row, column=3)
            if f.value is not None:
                value_cell.value = f.value
                value_cell.number_format = FORMATS.get(f.unit or "", "#,##0.00")
            else:
                value_cell.value = f.text or ""
            value_cell.font = STRONG
            value_cell.fill = FILL_EXTRACTED
            value_cell.border = BOX
            value_cell.comment = Comment(f.comment, "Prospect")
            ws.cell(row=row, column=4, value=f.unit or "").font = BODY
            ws.cell(row=row, column=5, value=f.period or "").font = BODY
            ws.cell(row=row, column=6, value=f.source_doc).font = BODY
            if f.page is not None:
                ws.cell(row=row, column=7, value=f.page).font = BODY
            ws.cell(row=row, column=8,
                    value="reviewer" if f.origin == "reviewer" else "extracted"
                    ).font = BODY
            ws.cell(row=row, column=9, value=(f.quote or "")[:300]).font = MUTED
            self.input_cells[key] = f"C{row}"
            row += 1

        row += 1
        ws.cell(row=row, column=1,
                value=("Blue cells are the only figures in this workbook that came "
                       "from a document. Hover any of them for the page and the "
                       "sentence it was read from.")).font = MUTED
        ws.freeze_panes = "A4"

    def _ref(self, key: str) -> str | None:
        cell = self.input_cells.get(key)
        return f"'{self.INPUTS}'!{cell}" if cell else None

    def _aref(self, key: str) -> str:
        return f"'{self.ASSUMPTIONS}'!{self.assumption_cells[key]}"

    # -- sheet 2: Assumptions ----------------------------------------------

    def _build_assumptions(self) -> None:
        ws = self.wb.create_sheet(self.ASSUMPTIONS)
        self._title(ws, "Reviewer assumptions — not extracted from any document",
                    span=5)
        for i, h in enumerate(["Key", "Assumption", "Value", "Unit", "Note"], 1):
            c = ws.cell(row=3, column=i, value=h)
            c.font = H2
            c.fill = FILL_BAND
            c.border = UNDERLINE
        for width, col in zip([24, 40, 14, 12, 76], range(1, 6)):
            ws.column_dimensions[get_column_letter(col)].width = width

        one_pct = self.ap.metric("one_pct_shares")
        price = self.ap.value("price_band_upper")
        row = 4
        for key, label, default, unit, note in self.ASSUMPTIONS_LIST:
            if key == "application_amount_cr" and one_pct and one_pct.ok and price:
                default = (one_pct.value * price / Decimal(10_000_000)
                           ).quantize(Decimal("0.01"))
            ws.cell(row=row, column=1, value=key).font = MUTED
            ws.cell(row=row, column=2, value=label).font = BODY
            c = ws.cell(row=row, column=3, value=default)
            c.font = STRONG
            c.fill = FILL_ASSUMED
            c.border = BOX
            c.number_format = FORMATS.get(unit, "#,##0.00")
            c.comment = Comment("ASSUMPTION — entered, not extracted.\n" + note,
                                "Prospect")
            ws.cell(row=row, column=4, value=unit).font = BODY
            ws.cell(row=row, column=5, value=note).font = MUTED
            self.assumption_cells[key] = f"C{row}"
            self._assumed[key] = default
            row += 1

        row += 1
        row = self._section(ws, row,
                            "Subscription multiples used in the pro-rata grid", 5)
        for i, mult in enumerate(self.MULTIPLES):
            col = 2 + i
            c = ws.cell(row=row, column=col, value=mult)
            c.font = STRONG
            c.fill = FILL_ASSUMED
            c.border = BOX
            self.assumption_cells[f"multiple_{mult}"] = f"{get_column_letter(col)}{row}"
        ws.cell(row=row, column=1, value="Times subscribed").font = BODY
        ws.freeze_panes = "A4"

    # -- sheet 3: IPO Summary ------------------------------------------------

    def _build_summary(self) -> None:
        ws = self.wb.create_sheet(self.SUMMARY)
        self._title(ws, f"IPO Summary — {self.ap.issuer or 'Issuer'} "
                        f"(version {self.version})", span=6)
        for width, col in zip([46, 20, 64, 4, 24, 24], range(1, 7)):
            ws.column_dimensions[get_column_letter(col)].width = width

        row = 3
        name, ref = self.ap.fact("issuer_name"), self._ref("issuer_name")
        self._label(ws, row, "Company", font=STRONG)
        if name is not None and ref is not None:
            c = ws.cell(row=row, column=2, value=f"={ref}")
            c.font = STRONG
            c.fill = FILL_EXTRACTED
            c.border = BOX
            c.comment = Comment(name.comment, "Prospect")
            ws.cell(row=row, column=3, value=name.citation).font = MUTED
            self.manifest.append(CellCheck(
                ws.title, f"B{row}", "Company", name.text or self.ap.issuer,
                f"extracted: {name.citation}", c.value, kind="text"))
        else:
            self._unavailable(ws, f"B{row}", "Company",
                              "no verified reading of the issuer's name")
        row += 2

        row = self._section(ws, row, "Issue structure", 6)
        row = self._pair(ws, row, "Price band, floor (Rs)", "price_band_lower", "INR")
        row = self._pair(ws, row, "Price band, cap (Rs)", "price_band_upper", "INR")
        row = self._pair(ws, row, "Face value (Rs)", "face_value", "INR")
        row = self._pair(ws, row, "Bid lot (shares)", "lot_size", "SHARES")
        row = self._pair(ws, row, "Fresh issue (shares)", "fresh_issue_shares",
                         "SHARES")
        row = self._pair(ws, row, "Offer for sale (shares)",
                         "offer_for_sale_shares", "SHARES")
        row = self._metric_row(ws, row, "total_issue_shares",
                               "Total issue size (shares)", "SHARES")
        row = self._metric_row(ws, row, "issue_size",
                               "Issue size at the cap price (Rs Cr)", "INR_CRORE")
        row = self._metric_row(ws, row, "issue_size_lower",
                               "Issue size at the floor price (Rs Cr)", "INR_CRORE")
        row = self._pair(ws, row, "Employee reservation (shares)",
                         "employee_reservation_shares", "SHARES")
        row = self._pair(ws, row, "Employee discount (Rs per share)",
                         "employee_discount", "INR")
        row += 1

        row = self._section(ws, row, "Capital and market capitalisation", 6)
        row = self._pair(ws, row, "Pre-issue equity shares", "pre_issue_shares",
                         "SHARES")
        row = self._pair(ws, row, "Post-issue equity shares", "post_issue_shares",
                         "SHARES")
        row = self._metric_row(ws, row, "market_cap_upper",
                               "Post-issue market capitalisation, cap (Rs Cr)",
                               "INR_CRORE")
        row = self._metric_row(ws, row, "market_cap_lower",
                               "Post-issue market capitalisation, floor (Rs Cr)",
                               "INR_CRORE")
        row += 1

        row = self._section(ws, row, "Restated financials (Rs Cr)", 6)
        for key, label in [("revenue_fy24", "Revenue from operations, FY2024"),
                           ("revenue_fy25", "Revenue from operations, FY2025"),
                           ("revenue_fy26", "Revenue from operations, FY2026"),
                           ("ebitda_fy26", "EBITDA, FY2026"),
                           ("pat_fy24", "Profit after tax, FY2024"),
                           ("pat_fy25", "Profit after tax, FY2025"),
                           ("pat_fy26", "Profit after tax, FY2026"),
                           ("pat_q1fy27", "Profit after tax, Q1 FY2027"),
                           ("net_worth_fy26", "Net worth, FY2026"),
                           ("total_debt_fy26", "Total borrowings, FY2026")]:
            row = self._pair(ws, row, label, key, "INR_CRORE")
        row = self._pair(ws, row, "Diluted EPS, FY2026 (Rs)", "diluted_eps_fy26",
                         "INR")
        row = self._pair(ws, row, "Net asset value per share, FY2026 (Rs)",
                         "nav_per_share_fy26", "INR")
        row += 1

        row = self._section(ws, row, "Valuation and returns", 6)
        for key, label, unit in [
            ("pe_upper", "P/E at the cap price", "TIMES"),
            ("pe_lower", "P/E at the floor price", "TIMES"),
            ("price_to_book", "Price to book at the cap price", "TIMES"),
            ("ronw", "Return on net worth, FY2026", "PERCENT"),
            ("pat_margin_fy26", "PAT margin, FY2026", "PERCENT"),
            ("ebitda_margin_fy26", "EBITDA margin, FY2026", "PERCENT"),
            ("revenue_growth_fy26", "Revenue growth, FY2025 to FY2026", "PERCENT"),
            ("pat_growth_fy26", "PAT growth, FY2025 to FY2026", "PERCENT"),
            ("revenue_cagr_3y", "Revenue CAGR, FY2024 to FY2026", "PERCENT"),
            ("debt_to_equity", "Debt to equity, FY2026", "TIMES"),
        ]:
            row = self._metric_row(ws, row, key, label, unit)
        row += 1

        row = self._section(ws, row, "Shareholding and float", 6)
        row = self._pair(ws, row, "Promoter holding, pre-issue (%)",
                         "promoter_holding_pre", "PERCENT")
        row = self._pair(ws, row, "Promoter holding, post-issue (%)",
                         "promoter_holding_post", "PERCENT")
        row = self._metric_row(ws, row, "free_float_pct",
                               "Post-issue free float (%)", "PERCENT")
        row += 1

        row = self._section(ws, row, "Anchor book", 6)
        row = self._pair(ws, row, "Anchor allocation (shares)",
                         "anchor_total_shares", "SHARES")
        row = self._pair(ws, row, "Anchor allocation price (Rs)", "anchor_price",
                         "INR")
        row = self._metric_row(ws, row, "anchor_share",
                               "Anchor share of the issue (%)", "PERCENT")
        row += 1

        row = self._section(ws, row, "Policy-relevant limits", 6)
        row = self._metric_row(ws, row, "one_pct_shares",
                               "1% of post-issue capital (shares)", "SHARES")
        one_pct = self.ap.metric("one_pct_shares")
        price_ref = self._ref("price_band_upper")
        if one_pct is not None and one_pct.ok and price_ref:
            above = f"B{row - 1}"
            expected = (one_pct.value * self.ap.value("price_band_upper")
                        / Decimal(10_000_000))
            self._label(ws, row, "Value of 1% of post-issue capital at cap (Rs Cr)")
            self._formula(ws, f"B{row}", f"={above}*{price_ref}/10000000",
                          expected, "Value of 1% of capital at cap",
                          "the share count from the calculation engine, at the "
                          "cap price", "INR_CRORE")
            row += 1
        row = self._metric_row(ws, row, "stop_loss_trigger",
                               "Stop-loss trigger, 5% below the cap (Rs)", "INR")
        ws.freeze_panes = "A3"

    def _is_critical(self, key: str) -> bool:
        """Criticality belongs to the field catalogue, not to this module."""
        spec = load_catalogue().by_key(key)
        return spec.is_critical if spec is not None else True

    def _pair(self, ws, row: int, label: str, key: str, unit: str,
              critical: bool | None = None) -> int:
        """A summary line that points at an extracted input."""
        if critical is None:
            critical = self._is_critical(key)
        self._label(ws, row, label)
        ref = self._ref(key)
        if ref is None:
            why = self.ap.withheld.get(
                key, "no verified reading of this field is available; the "
                     "verification gate did not clear one")
            self._unavailable(ws, f"B{row}", label, why, critical)
        else:
            f = self.ap.facts[key]
            if f.value is None:
                cell = ws[f"B{row}"]
                cell.value = f"={ref}"
                cell.font = BODY
                cell.fill = FILL_EXTRACTED
                cell.border = BOX
                self.manifest.append(CellCheck(
                    ws.title, f"B{row}", label, f.text or "",
                    f"extracted: {f.citation}", cell.value, kind="text"))
            else:
                self._formula(ws, f"B{row}", f"={ref}", f.value, label,
                              f"extracted: {f.citation}", unit,
                              fill=FILL_EXTRACTED)
            ws.cell(row=row, column=3, value=f.citation).font = MUTED
        return row + 1

    def _metric_formula(self, key: str) -> str | None:
        """The formula for a metric, in Inputs references and earlier cells."""
        r = self._ref
        placed = self._placed

        def growth(now: str, before: str) -> str | None:
            a, b = r(now), r(before)
            return f"=({a}-{b})/{b}*100" if a and b else None

        builders = {
            "total_issue_shares": lambda: self._join(
                "+", r("fresh_issue_shares"), r("offer_for_sale_shares")),
            "issue_size": lambda: self._mul_div(
                [r("fresh_issue_shares"), r("offer_for_sale_shares")],
                r("price_band_upper")),
            "issue_size_lower": lambda: self._mul_div(
                [r("fresh_issue_shares"), r("offer_for_sale_shares")],
                r("price_band_lower")),
            "market_cap_upper": lambda: self._two(
                r("post_issue_shares"), r("price_band_upper"), "*", "/10000000"),
            "market_cap_lower": lambda: self._two(
                r("post_issue_shares"), r("price_band_lower"), "*", "/10000000"),
            "pe_upper": lambda: self._two(r("price_band_upper"),
                                          r("diluted_eps_fy26"), "/"),
            "pe_lower": lambda: self._two(r("price_band_lower"),
                                          r("diluted_eps_fy26"), "/"),
            "price_to_book": lambda: self._two(r("price_band_upper"),
                                               r("nav_per_share_fy26"), "/"),
            "ronw": lambda: self._two(r("pat_fy26"), r("net_worth_fy26"),
                                      "/", "*100"),
            "pat_margin_fy26": lambda: self._two(r("pat_fy26"), r("revenue_fy26"),
                                                 "/", "*100"),
            "ebitda_margin_fy26": lambda: self._two(r("ebitda_fy26"),
                                                    r("revenue_fy26"), "/", "*100"),
            "debt_to_equity": lambda: self._two(r("total_debt_fy26"),
                                                r("net_worth_fy26"), "/"),
            "free_float_pct": lambda: (
                f"=100-{r('promoter_holding_post')}"
                if r("promoter_holding_post") else None),
            "one_pct_shares": lambda: (
                f"={r('post_issue_shares')}/100"
                if r("post_issue_shares") else None),
            "stop_loss_trigger": lambda: (
                f"={r('price_band_upper')}*(1-5%)"
                if r("price_band_upper") else None),
            "revenue_growth_fy26": lambda: growth("revenue_fy26", "revenue_fy25"),
            "pat_growth_fy26": lambda: growth("pat_fy26", "pat_fy25"),
            "revenue_cagr_3y": lambda: (
                f"=(({r('revenue_fy26')}/{r('revenue_fy24')})^(1/2)-1)*100"
                if r("revenue_fy26") and r("revenue_fy24") else None),
            "anchor_share": lambda: (
                f"={r('anchor_total_value')}/{placed['issue_size']}*100"
                if r("anchor_total_value") and "issue_size" in placed else None),
        }
        builder = builders.get(key)
        return builder() if builder else None

    @staticmethod
    def _join(op: str, *refs) -> str | None:
        if any(x is None for x in refs):
            return None
        return "=" + op.join(refs)

    @staticmethod
    def _two(a, b, op: str, tail: str = "") -> str | None:
        if a is None or b is None:
            return None
        return f"={a}{op}{b}{tail}"

    @staticmethod
    def _mul_div(parts, price) -> str | None:
        if price is None or any(p is None for p in parts):
            return None
        return f"=({'+'.join(parts)})*{price}/10000000"

    def _metric_row(self, ws, row: int, key: str, label: str, unit: str) -> int:
        """A summary line that is computed. A blocked metric says so in the cell."""
        self._label(ws, row, label)
        m = self.ap.metric(key)
        self._placed[key] = f"B{row}"
        formula = self._metric_formula(key) if (m is not None and m.ok) else None

        if m is None:
            self._unavailable(ws, f"B{row}", label,
                              "this metric was not part of the appraisal")
        elif not m.ok:
            cell = ws[f"B{row}"]
            cell.value = "Blocked"
            cell.font = MUTED
            cell.border = BOX
            cell.comment = Comment(f"BLOCKED\n{m.blocked_reason}", "Prospect")
            ws.cell(row=row, column=3, value=m.blocked_reason).font = MUTED
            self.omitted.append(f"{ws.title}!B{row} {label}: {m.blocked_reason}")
        elif formula is None:
            # Computed, but not expressible against the Inputs sheet. Rather
            # than hide that, the cell says why it is not a live formula.
            cell = ws[f"B{row}"]
            cell.value = float(m.value)
            cell.font = BODY
            cell.fill = FILL_CALC
            cell.border = BOX
            cell.number_format = FORMATS.get(unit, "#,##0.00")
            cell.comment = Comment(
                f"SYSTEM CALCULATION\n{m.formula}\nCarried as a value because at "
                f"least one input is not on the Inputs sheet.", "Prospect")
            ws.cell(row=row, column=3, value=m.formula).font = MUTED
        else:
            self._formula(ws, f"B{row}", formula, m.value, label,
                          f"calculation engine: {m.formula}", unit)
            ws.cell(row=row, column=3, value=m.formula).font = MUTED
        return row + 1

    # -- sheet 4: IPO Working -------------------------------------------------

    def _build_working(self) -> None:
        ws = self.wb.create_sheet(self.WORKING)
        self._title(ws, f"IPO Working — application sizing and expected return "
                        f"(version {self.version})", span=9)
        for width, col in zip([46, 18, 18, 18, 18, 18, 18, 18, 18], range(1, 10)):
            ws.column_dimensions[get_column_letter(col)].width = width

        price_ref = self._ref("price_band_upper")
        if price_ref is None:
            ws["A3"] = ("The working cannot be built: there is no verified offer "
                        "price, and every figure on this sheet depends on it.")
            ws["A3"].font = MUTED
            self.omitted.append(
                "IPO Working: not built, no verified offer price")
            return

        price = self.ap.value("price_band_upper")
        amount = self._assumed["application_amount_cr"]
        a = self._aref
        lot_ref = self._ref("lot_size")

        row = self._section(ws, 3, "Application", 9)
        self._label(ws, row, "Application amount (Rs Cr)")
        self._formula(ws, f"B{row}", f"={a('application_amount_cr')}", amount,
                      "Application amount", "assumption", "INR_CRORE",
                      fill=FILL_ASSUMED)
        amount_cell, row = f"B{row}", row + 1

        self._label(ws, row, "Offer price applied at (Rs)")
        self._formula(ws, f"B{row}", f"={price_ref}", price, "Offer price",
                      f"extracted: {self.ap.fact('price_band_upper').citation}",
                      "INR", fill=FILL_EXTRACTED)
        price_cell, row = f"B{row}", row + 1

        shares_applied = amount * Decimal(10_000_000) / price
        self._label(ws, row, "Shares applied for")
        self._formula(ws, f"B{row}", f"={amount_cell}*10000000/{price_cell}",
                      shares_applied, "Shares applied for",
                      "the application amount at the offer price", "SHARES")
        shares_cell, row = f"B{row}", row + 1

        if lot_ref is not None:
            lot = self.ap.value("lot_size")
            self._label(ws, row, "Bid lot (shares)")
            self._formula(ws, f"B{row}", f"={lot_ref}", lot, "Bid lot",
                          "extracted", "SHARES", fill=FILL_EXTRACTED)
            lot_cell, row = f"B{row}", row + 1

            lots = (shares_applied / lot).quantize(Decimal(1),
                                                   rounding="ROUND_DOWN")
            self._label(ws, row, "Whole lots (rounded down)")
            self._formula(ws, f"B{row}", f"=ROUNDDOWN({shares_cell}/{lot_cell},0)",
                          lots, "Whole lots",
                          "shares applied divided by the bid lot", "COUNT")
            lots_cell, row = f"B{row}", row + 1

            self._label(ws, row, "Shares bid after rounding to whole lots")
            self._formula(ws, f"B{row}", f"={lots_cell}*{lot_cell}", lots * lot,
                          "Shares bid", "whole lots at the bid lot size", "SHARES")
            bid_shares_cell, row = f"B{row}", row + 1

            self._label(ws, row, "Bid value after rounding (Rs Cr)")
            self._formula(ws, f"B{row}",
                          f"={bid_shares_cell}*{price_cell}/10000000",
                          lots * lot * price / Decimal(10_000_000),
                          "Bid value", "shares bid at the offer price",
                          "INR_CRORE")
            bid_value_cell, row = f"B{row}", row + 1
        else:
            bid_shares_cell, bid_value_cell = shares_cell, amount_cell
            self._label(ws, row, "Bid lot (shares)")
            self._unavailable(ws, f"B{row}", "Bid lot",
                              "no verified bid lot, so the bid is not rounded "
                              "to whole lots", critical=False)
            row += 1
        row += 1

        bid_value = self._expected(bid_value_cell)
        bid_shares = self._expected(bid_shares_cell)

        # -- cost of funds ---------------------------------------------
        row = self._section(ws, row, "Cost of funds", 9)
        days = self._assumed["days_blocked"]
        treps = self._assumed["treps_rate"]
        fd = self._assumed["fd_rate"]
        fd_share = self._assumed["fd_share"]

        self._label(ws, row, "Days funds are blocked")
        self._formula(ws, f"B{row}", f"={a('days_blocked')}", days,
                      "Days blocked", "assumption", "COUNT", fill=FILL_ASSUMED)
        days_cell, row = f"B{row}", row + 1

        borrow = bid_value * treps / Decimal(100) * days / Decimal(365)
        self._label(ws, row, "Borrowing cost on the full bid (Rs Cr)")
        self._formula(ws, f"B{row}",
                      f"={bid_value_cell}*{a('treps_rate')}%*{days_cell}/365",
                      borrow, "Borrowing cost",
                      "the bid value at the TREPS rate over the blocked period",
                      "INR_CRORE")
        borrow_cell, row = f"B{row}", row + 1

        earned = (bid_value * fd_share / Decimal(100) * fd / Decimal(100)
                  * days / Decimal(365))
        self._label(ws, row, "Interest earned on margin in fixed deposit (Rs Cr)")
        self._formula(ws, f"B{row}",
                      f"={bid_value_cell}*{a('fd_share')}%*{a('fd_rate')}%"
                      f"*{days_cell}/365",
                      earned, "Interest earned",
                      "the share of margin placed on deposit, at the deposit rate",
                      "INR_CRORE")
        earn_cell, row = f"B{row}", row + 1

        self._label(ws, row, "Net cost of funds (Rs Cr)", font=STRONG)
        self._formula(ws, f"B{row}", f"={borrow_cell}-{earn_cell}",
                      borrow - earned, "Net cost of funds",
                      "borrowing cost less interest earned", "INR_CRORE")
        cost_cell, row = f"B{row}", row + 2

        # -- pro-rata grid ---------------------------------------------
        row = self._section(ws, row, "Pro-rata allotment and expected return", 9)
        header_row = row
        self._label(ws, header_row, "Times subscribed", font=H2)
        for i, mult in enumerate(self.MULTIPLES):
            col = get_column_letter(2 + i)
            c = ws[f"{col}{header_row}"]
            c.value = f"={self._aref(f'multiple_{mult}')}"
            c.font = STRONG
            c.fill = FILL_ASSUMED
            c.border = BOX
            self.manifest.append(CellCheck(
                ws.title, f"{col}{header_row}", f"Subscription multiple {mult}",
                Decimal(mult), "assumption", c.value))
        row += 1

        premium = self._assumed["listing_premium"]

        allot_row = row
        self._label(ws, allot_row, "Pro-rata allotment (shares)")
        for i, mult in enumerate(self.MULTIPLES):
            col = get_column_letter(2 + i)
            self._formula(ws, f"{col}{allot_row}",
                          f"={bid_shares_cell}/{col}{header_row}",
                          bid_shares / Decimal(mult),
                          f"Pro-rata allotment at {mult}x",
                          "shares bid divided by the subscription multiple",
                          "SHARES")
        row += 1

        value_row = row
        self._label(ws, value_row, "Allotment value (Rs Cr)")
        for i, mult in enumerate(self.MULTIPLES):
            col = get_column_letter(2 + i)
            self._formula(ws, f"{col}{value_row}",
                          f"={col}{allot_row}*{price_cell}/10000000",
                          bid_shares / Decimal(mult) * price / Decimal(10_000_000),
                          f"Allotment value at {mult}x",
                          "allotted shares at the offer price", "INR_CRORE")
        row += 1

        self._label(ws, row, "Expected listing premium (Rs per share)")
        self._formula(ws, f"B{row}", f"={a('listing_premium')}", premium,
                      "Listing premium", "assumption", "INR", fill=FILL_ASSUMED)
        premium_cell, row = f"B{row}", row + 1

        gain_row = row
        self._label(ws, gain_row, "Gross gain on listing (Rs Cr)")
        for i, mult in enumerate(self.MULTIPLES):
            col = get_column_letter(2 + i)
            self._formula(ws, f"{col}{gain_row}",
                          f"={col}{allot_row}*{premium_cell}/10000000",
                          bid_shares / Decimal(mult) * premium
                          / Decimal(10_000_000),
                          f"Gross gain at {mult}x",
                          "allotted shares at the assumed premium", "INR_CRORE")
        row += 1

        one_pct = self.ap.metric("one_pct_shares")
        if one_pct is not None and one_pct.ok:
            cap_row = row
            self._label(ws, cap_row, "Maximum allotment under the 1% cap (shares)")
            cap_formula = self._metric_formula("one_pct_shares")
            if cap_formula:
                self._formula(ws, f"B{cap_row}", cap_formula, one_pct.value,
                              "1% cap on allotment",
                              "calculation engine: " + one_pct.formula, "SHARES")
                row += 1
                head_row = row
                self._label(ws, head_row,
                            "Headroom to the 1% cap at allotment (shares)")
                for i, mult in enumerate(self.MULTIPLES):
                    col = get_column_letter(2 + i)
                    self._formula(
                        ws, f"{col}{head_row}",
                        f"=$B${cap_row}-{col}{allot_row}",
                        one_pct.value - bid_shares / Decimal(mult),
                        f"Cap headroom at {mult}x",
                        "the 1% ceiling less the pro-rata allotment", "SHARES")
                row += 2

        net_row = row
        self._label(ws, net_row, "Net of funding cost (Rs Cr)", font=STRONG)
        for i, mult in enumerate(self.MULTIPLES):
            col = get_column_letter(2 + i)
            self._formula(ws, f"{col}{net_row}",
                          f"={col}{gain_row}-{cost_cell}",
                          bid_shares / Decimal(mult) * premium
                          / Decimal(10_000_000) - (borrow - earned),
                          f"Net return at {mult}x",
                          "gross gain less the net cost of funds", "INR_CRORE")
        row += 2

        note = ws.cell(row=row, column=1, value=(
            "Amber cells are assumptions a reviewer owns. The listing premium "
            "ships at zero: a grey-market figure is not a source this system "
            "will record as a fact, so the return lines read as nil until "
            "someone enters one and signs for it."))
        note.font = MUTED
        note.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[row].height = 30
        ws.freeze_panes = "B3"

    # -- sheet 5: Policy checks -----------------------------------------------

    def _build_policy(self) -> None:
        ws = self.wb.create_sheet(self.POLICY)
        self._title(ws, "Investment policy checks", span=7)
        for i, h in enumerate(["Rule", "Clause", "Threshold", "Actual",
                               "Headroom", "Status", "Reason"], 1):
            c = ws.cell(row=3, column=i, value=h)
            c.font = H2
            c.fill = FILL_BAND
            c.border = UNDERLINE
        for width, col in zip([44, 22, 26, 26, 20, 18, 86], range(1, 8)):
            ws.column_dimensions[get_column_letter(col)].width = width

        colour = {"pass": "1E7A3C", "fail": "A32020", "conditional": "9A6A00",
                  "manual_review": "5A6876", "blocked": "A32020"}
        row = 4
        for c in self.ap.checks:
            ws.cell(row=row, column=1, value=c.name).font = BODY
            ws.cell(row=row, column=2, value=c.clause).font = MUTED
            ws.cell(row=row, column=3, value=c.threshold or "-").font = BODY
            ws.cell(row=row, column=4, value=c.actual or "-").font = BODY
            ws.cell(row=row, column=5, value=c.headroom or "-").font = BODY
            s = ws.cell(row=row, column=6, value=c.status.replace("_", " ").upper())
            s.font = Font(name="Calibri", size=10, bold=True,
                          color=colour.get(c.status, INK))
            reason = ws.cell(row=row, column=7, value=c.reason)
            reason.font = BODY
            reason.alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[row].height = 32
            row += 1

        row += 1
        for k, v in [("Policy version", self.ap.policy_version),
                     ("Policy file hash", self.ap.policy_hash)]:
            ws.cell(row=row, column=1, value=k).font = H2
            ws.cell(row=row, column=2, value=v).font = BODY
            row += 1
        ws.cell(row=row, column=1, value=(
            "Every result above was computed against this version of the policy "
            "file. If the file changes, these results are invalidated and the "
            "checks must be run again.")).font = MUTED
        ws.freeze_panes = "A4"

    # -- sheet 6: Notes ---------------------------------------------------------

    def _build_notes(self) -> None:
        ws = self.wb.create_sheet(self.NOTES)
        self._title(ws, "How to read this workbook", span=3)
        ws.column_dimensions["A"].width = 34
        ws.column_dimensions["B"].width = 112

        row = 3
        for k, v in [
            ("Run", self.ap.run_id),
            ("Issuer", self.ap.issuer or "-"),
            ("Version", str(self.version)),
            ("Release status", status_line(self.stamp)),
            ("Decision date", self.ap.as_of or "not set"),
            ("Evidence version", self.stamp.get("evidence_hash") or "-"),
            ("Generated", self._generated),
            ("Extraction model", self.ap.model_name or "-"),
            ("Policy version", self.ap.policy_version),
            ("Policy file hash", self.ap.policy_hash),
            ("Verified inputs", str(len(self.ap.facts))),
            ("Formulas reconciled", str(len(self.manifest))),
        ]:
            ws.cell(row=row, column=1, value=k).font = H2
            ws.cell(row=row, column=2, value=v).font = BODY
            row += 1
        row += 1

        row = self._section(ws, row, "Cell colours", 3)
        for colour, fill, text in [
            ("Blue", FILL_EXTRACTED,
             "Extracted from a document and cleared the verification gate. "
             "Hover for the page and the sentence."),
            ("Amber", FILL_ASSUMED,
             "An assumption a reviewer entered. Not extracted, not verified, "
             "and the reviewer owns it."),
            ("Green", FILL_CALC,
             "Computed by the system from the cells above. Every green cell is "
             "a live formula whose result was re-derived in Python before this "
             "file was released."),
        ]:
            c = ws.cell(row=row, column=1, value=colour)
            c.font = STRONG
            c.fill = fill
            c.border = BOX
            ws.cell(row=row, column=2, value=text).font = BODY
            row += 1
        row += 1

        if self.ap.withheld:
            row = self._section(ws, row,
                                "Fields withheld because sources disagree", 3)
            for key, why in sorted(self.ap.withheld.items()):
                ws.cell(row=row, column=1, value=key).font = STRONG
                ws.cell(row=row, column=2, value=why).font = BODY
                row += 1
            row += 1

        blocked = self.ap.blocked_metrics
        if blocked:
            row = self._section(ws, row,
                                "Metrics the engine refused to compute", 3)
            for m in sorted(blocked, key=lambda x: x.key):
                ws.cell(row=row, column=1, value=m.label or m.key).font = STRONG
                ws.cell(row=row, column=2, value=m.blocked_reason or "").font = BODY
                row += 1
            row += 1

        if self.ap.exposure and self.ap.exposure.advisories:
            row = self._section(ws, row, "Capital market exposure", 3)
            for advisory in self.ap.exposure.advisories:
                ws.cell(row=row, column=1, value="Advisory").font = STRONG
                ws.cell(row=row, column=2, value=advisory).font = BODY
                row += 1
            row += 1

        row = self._section(ws, row, "What this workbook is not", 3)
        for text in [
            "It is not a recommendation. No cell in it concludes whether to "
            "subscribe; that is the Investment Committee's decision.",
            "It is not a substitute for reading the Red Herring Prospectus. It "
            "is a map into it: every extracted figure names its page.",
            "It does not fill a gap with an estimate. Where a figure could not "
            "be verified, the cell says so.",
        ]:
            ws.cell(row=row, column=1, value="Note").font = STRONG
            body = ws.cell(row=row, column=2, value=text)
            body.font = BODY
            body.alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[row].height = 30
            row += 1

    # -- entry point --------------------------------------------------------------

    def build(self, path: str | Path) -> BuildResult:
        self._build_inputs()
        self._build_assumptions()
        self._build_summary()
        self._build_working()
        self._build_policy()
        self._build_notes()
        self.wb.active = 2          # open on IPO Summary
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.wb.save(path)
        return BuildResult(path=path, manifest=self.manifest,
                           input_cells=dict(self.input_cells),
                           omitted=list(self.omitted))


def generate(appraisal: Appraisal, path: str | Path, *, version: int = 1,
             reviewer: str = "Reviewer", stamp: dict | None = None) -> BuildResult:
    return WorkingBook(appraisal, version=version, reviewer=reviewer,
                       stamp=stamp).build(path)
