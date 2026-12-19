"""The IPO Working, and the reconciliation that releases it.

These tests do two things. They check that the workbook says what the
appraisal says, and they check that the reconciler notices when it does not
-- which is the more important of the two, because a reconciler that cannot
fail is decoration.
"""

from __future__ import annotations

from decimal import Decimal

import openpyxl
import pytest

from backend.models.core import Conflict, ExtractedField
from backend.services.engine import appraisal as ap
from backend.services.output import excel_gen, reconciler
from backend.services.output.excel_gen import CellCheck
from backend.services.output.reconciler import NotReconciled, _Book
from backend.tests.conftest import RUN

SUMMARY = excel_gen.WorkingBook.SUMMARY
WORKING = excel_gen.WorkingBook.WORKING
INPUTS = excel_gen.WorkingBook.INPUTS


@pytest.fixture
def built(tonbo_full, tmp_path):
    appraisal = ap.build(tonbo_full, RUN, model_name="seed")
    result = excel_gen.generate(appraisal, tmp_path / "working.xlsx", version=1)
    return appraisal, result


@pytest.fixture
def book(built):
    return openpyxl.load_workbook(built[1].path)


# ------------------------------------------------------- reconciliation

def test_the_generated_workbook_reconciles(built):
    _, result = built
    report = reconciler.reconcile(result.path, result.manifest)
    assert report.ok, report.summary()
    assert report.checked == report.matched == len(result.manifest)
    assert report.checked > 50, "the workbook should be mostly formulas"


def test_nothing_in_the_file_escapes_the_manifest(built):
    """Every formula written must be one the reconciler checked."""
    _, result = built
    report = reconciler.reconcile(result.path, result.manifest)
    assert report.unchecked_formulas == []


def test_a_wrong_constant_is_caught(built):
    """The classic error: a crore divisor written as a lakh divisor."""
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    cell = wb[SUMMARY]["B13"]
    assert "10000000" in cell.value
    cell.value = cell.value.replace("10000000", "100000")
    wb.save(result.path)

    report = reconciler.reconcile(result.path, result.manifest)
    assert not report.ok and report.status == "divergent"
    assert any(d.cell == "B13" for d in report.divergences)
    detail = str(report.divergences[0])
    assert "852.18322" in detail, "the report must name the figure it expected"


def test_a_reference_pointing_at_the_wrong_row_is_caught(built):
    """A value check would never see this; only evaluating the formula does."""
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    pe = wb[SUMMARY]["B39"].value                   # price / diluted EPS
    wb[SUMMARY]["B39"] = pe.replace("/'Inputs'!C", "/'Inputs'!B")
    wb.save(result.path)

    report = reconciler.reconcile(result.path, result.manifest)
    assert not report.ok
    assert any(d.cell == "B39" for d in
               report.divergences + report.unverifiable)


def test_a_pasted_value_where_a_formula_belongs_is_caught(built):
    """Overwriting a live formula with its own answer still fails."""
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    wb[SUMMARY]["B21"] = 4009.747                   # the right number, pasted
    wb.save(result.path)

    report = reconciler.reconcile(result.path, result.manifest)
    assert not report.ok and report.status == "unverifiable"
    assert any("not a formula" in d.reason for d in report.unverifiable)


def test_a_text_cell_pointing_at_the_wrong_row_is_caught(built):
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    wb[SUMMARY]["B3"] = f"='{INPUTS}'!C4"           # some other field's value
    wb.save(result.path)

    report = reconciler.reconcile(result.path, result.manifest)
    assert not report.ok
    assert any(d.cell == "B3" for d in report.divergences + report.unverifiable)


def test_release_refuses_a_divergent_file(built):
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    wb[SUMMARY]["B13"] = "=1+1"
    wb.save(result.path)

    with pytest.raises(NotReconciled) as caught:
        reconciler.require(result.path, result.manifest)
    assert caught.value.report.status == "divergent"


def test_the_reconciler_does_not_pass_an_empty_manifest(built):
    _, result = built
    report = reconciler.reconcile(result.path, [])
    assert not report.ok, "checking nothing is not the same as checking out"


def test_tolerance_is_exactly_zero():
    assert reconciler.TOLERANCE == Decimal(0)


# ------------------------------------------------------------- contents

@pytest.mark.parametrize("cell, expected", [
    ("B13", "852.18322"),        # issue size at the cap
    ("B21", "4009.747"),         # post-issue market capitalisation
    ("B53", "85.44"),            # free float
    ("B61", "572821"),           # 1% of post-issue capital
    ("B63", "665.00"),           # stop-loss trigger
])
def test_the_workbook_computes_the_case_figures(built, cell, expected):
    _, result = built
    assert _Book(result.path).evaluate(SUMMARY, cell) == Decimal(expected)


def test_the_calculation_sheets_hold_no_typed_numbers(built):
    """A pasted number cannot be traced, so there are none."""
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    offenders = []
    for name in (SUMMARY, WORKING):
        for row in wb[name].iter_rows():
            for c in row:
                if isinstance(c.value, (int, float)):
                    offenders.append(f"{name}!{c.coordinate} = {c.value}")
    assert offenders == [], (
        "these cells carry a typed number instead of a formula: "
        + "; ".join(offenders))


def test_every_extracted_input_carries_its_page_and_quote(built):
    appraisal, result = built
    wb = openpyxl.load_workbook(result.path)
    ws = wb[INPUTS]
    seen = 0
    for key, cell in result.input_cells.items():
        comment = ws[cell].comment
        assert comment is not None, f"{key} has no provenance comment"
        fact = appraisal.fact(key)
        assert fact.source_doc in comment.text
        if fact.page is not None:
            assert f"p.{fact.page}" in comment.text
        if fact.quote:
            assert fact.quote[:30] in comment.text
        seen += 1
    assert seen == len(appraisal.facts)


def test_a_missing_field_says_so_rather_than_sitting_blank(built):
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    cell = wb[SUMMARY]["B28"]                       # EBITDA, not extracted
    assert cell.value.startswith(excel_gen.NOT_AVAILABLE)
    assert cell.comment is not None


def test_a_blocked_metric_says_blocked_and_explains(built):
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    cell = wb[SUMMARY]["B44"]                       # EBITDA margin
    assert cell.value == "Blocked"
    assert "ebitda_fy26" in cell.comment.text


def test_assumptions_sit_apart_from_extracted_facts(built):
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    ws = wb[excel_gen.WorkingBook.ASSUMPTIONS]
    keys = [ws.cell(row=r, column=1).value for r in range(4, 12)]
    assert "listing_premium" in keys
    assert "treps_rate" in keys
    for r in range(4, 10):
        comment = ws.cell(row=r, column=3).comment
        assert comment is not None and "ASSUMPTION" in comment.text


def test_the_listing_premium_ships_at_zero(built):
    """A grey market figure is not a fact, so the return lines start at nil."""
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    ws = wb[excel_gen.WorkingBook.ASSUMPTIONS]
    row = next(r for r in range(4, 12)
               if ws.cell(row=r, column=1).value == "listing_premium")
    assert Decimal(repr(ws.cell(row=row, column=3).value)) == Decimal("0")


def test_the_application_defaults_to_the_policy_ceiling(built):
    """1% of post-issue capital at the cap price: 572,821 x 700 = 40.10 Cr."""
    _, result = built
    wb = openpyxl.load_workbook(result.path)
    ws = wb[excel_gen.WorkingBook.ASSUMPTIONS]
    # openpyxl writes numbers as floats, so compare numerically.
    assert Decimal(repr(ws["C4"].value)) == Decimal("40.10")


def test_the_policy_sheet_stamps_the_version_on_every_check(built):
    appraisal, result = built
    wb = openpyxl.load_workbook(result.path)
    ws = wb[excel_gen.WorkingBook.POLICY]
    rows = [[ws.cell(row=r, column=c).value for c in range(1, 8)]
            for r in range(4, 4 + len(appraisal.checks))]
    assert len(rows) == 7
    for row in rows:
        assert row[1], "a check with no clause reference is not auditable"
    text = "\n".join(str(ws.cell(row=r, column=2).value) for r in range(4, 20))
    assert appraisal.policy_hash in text


def test_a_withheld_field_is_named_in_the_notes(tonbo_full, tmp_path):
    tonbo_full.add(Conflict(run_id=RUN, field_key="price_band_upper",
                            label="Price band, cap", candidates=[],
                            resolved=False))
    tonbo_full.commit()
    appraisal = ap.build(tonbo_full, RUN)
    result = excel_gen.generate(appraisal, tmp_path / "w.xlsx")

    wb = openpyxl.load_workbook(result.path)
    notes = "\n".join(
        str(c.value) for row in wb[excel_gen.WorkingBook.NOTES].iter_rows()
        for c in row if c.value)
    assert "price_band_upper" in notes
    assert "disagree" in notes

    # and the sheet that depends on the price cannot be built at all
    working = wb[WORKING]
    assert "no verified offer price" in str(working["A3"].value)

    # whatever is left must still reconcile
    assert reconciler.reconcile(result.path, result.manifest).ok


def test_a_reviewer_correction_moves_the_whole_workbook(tonbo_full, tmp_path):
    """The point of live formulas: one edit, and everything downstream follows."""
    before = ap.build(tonbo_full, RUN)
    first = excel_gen.generate(before, tmp_path / "v1.xlsx", version=1)
    assert _Book(first.path).evaluate(SUMMARY, "B21") == Decimal("4009.747")

    row = tonbo_full.query(ExtractedField).filter_by(
        field_key="price_band_upper").one()
    row.canonical_text = "710"
    row.raw_value = "710"
    tonbo_full.commit()

    after = ap.build(tonbo_full, RUN)
    second = excel_gen.generate(after, tmp_path / "v2.xlsx", version=2)
    assert _Book(second.path).evaluate(SUMMARY, "B21") == Decimal("4067.0291")
    assert reconciler.reconcile(second.path, second.manifest).ok
    assert first.path.exists(), "regeneration must not overwrite the earlier version"
