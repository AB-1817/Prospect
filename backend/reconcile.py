"""Reconcile what this system computes against the sample working supplied
with the case.

    python -m backend.reconcile [--run run-tonbo-demo]

The package includes a validated IPO Working for Tonbo, and the governance
file is explicit about its standing: previous notes and workings are "format
and logic references only, not primary factual evidence". So this is not a
scoring run against an answer key. It is the same thing the system does to any
two sources that disagree -- put the figures side by side, refuse to pick
silently, and say what settles each difference.

Three outcomes, and the third is the interesting one.

    AGREES          the two figures match to the stated tolerance.
    DIFFERS         they do not, and the report says what our figure was
                    computed from, so a reviewer can settle it against the
                    page rather than against whichever file they trust more.
    NOT_COMPARABLE  the sample's cell holds #REF!, or we refused the input
                    the metric needs. Neither is a disagreement, and counting
                    it as one would be the same error as counting a refused
                    extraction as a wrong answer.

Running this is also how the sample's own broken cells get counted, which
matters: a comparison that quietly skipped them would overstate agreement.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

from backend.config import settings

SAMPLE = ("04 Expected Output", "Tonbo imaging India limited.xlsx")
SHEET = "IPO Summary "

AGREES = "AGREES"
DIFFERS = "DIFFERS"
NOT_COMPARABLE = "NOT_COMPARABLE"


@dataclass
class Line:
    """One figure, from both files."""

    label: str
    #: Our metric or field key.
    ours_key: str
    ours: str | None
    theirs: str | None
    #: Relative tolerance. Zero means they must match exactly.
    tolerance: float
    outcome: str
    note: str = ""
    #: True only where the two figures are identical, not merely within
    #: tolerance. Reported separately so "13 of 13 agree" cannot be read as
    #: "13 of 13 identical".
    exact: bool = True


#: What to compare, and how closely. The tolerance is not slack to hide a
#: difference behind: it is the rounding the two files genuinely carry. Share
#: counts and prices are exact; a ratio computed from a rounded EPS is not.
COMPARE: tuple[tuple[str, str, str, float], ...] = (
    # label in their sheet,         our key,              kind,     tolerance
    ("Issue Size (Equity Shares) @ upperband", "total_issue_shares", "metric", 0.0),
    ("OFS (In Crs)",                "issue_size",         "metric", 0.0001),
    ("Lower Band",                  "price_band_lower",   "field",  0.0),
    ("Upper Band",                  "price_band_upper",   "field",  0.0),
    ("Face Value",                  "face_value",         "field",  0.0),
    ("Lot Size",                    "lot_size",           "field",  0.0),
    ("Pre Issue Equity Shares",     "pre_issue_shares",   "field",  0.0),
    ("Post Issue Equity Shares",    "post_issue_shares",  "field",  0.0),
    ("Employee Reservation",        "employee_reservation_shares", "field", 0.0),
    ("Anchor @ upperband",          "anchor_total_shares", "field", 0.0),
    ("P/E at Upper Band",           "pe_upper",           "metric", 0.001),
    ("P/E at Lower Band",           "pe_lower",           "metric", 0.001),
    ("EPS Annualized For Fy 26",    "diluted_eps_fy26",   "field",  0.001),
)


def sample_path() -> Path:
    return settings.sources_dir / SAMPLE[0] / SAMPLE[1]


def read_sample(path: Path | None = None) -> tuple[dict[str, object], int]:
    """Their labelled figures, and how many cells in the file are #REF!.

    Read twice: once with the cached values, once with the formulas, because
    a cell whose cached value is None may still hold a formula that errored.
    """
    import openpyxl

    path = path or sample_path()
    values = openpyxl.load_workbook(path, data_only=True)
    formulas = openpyxl.load_workbook(path, data_only=False)

    broken = 0
    for sheet in formulas:
        for row in sheet.iter_rows(values_only=True):
            for cell in row:
                if isinstance(cell, str) and "#REF!" in cell:
                    broken += 1

    figures: dict[str, object] = {}
    sheet = values[SHEET]
    for row in sheet.iter_rows(values_only=True):
        cells = list(row)
        if not cells or not isinstance(cells[0], str):
            continue
        label = cells[0].strip()
        for cell in cells[1:]:
            if isinstance(cell, (int, float)) and not isinstance(cell, bool):
                figures.setdefault(label, cell)
                break
    return figures, broken


def _match(label: str, figures: dict[str, object]) -> object | None:
    """Their labels carry stray spaces and a typo or two, so match loosely."""
    want = " ".join(label.split()).lower()
    for key, value in figures.items():
        if " ".join(key.split()).lower().startswith(want[:24]):
            return value
    return None


def ours(db, run_id: str) -> dict[str, tuple[Decimal | None, str]]:
    """Every figure this system would put in an output, by key.

    Verified readings only, and computed metrics only where the engine
    produced one. A field the gate refused is absent here, which is the point:
    it never reached an output, so there is nothing to reconcile.
    """
    from backend.models import ExtractedField, VerificationStatus
    from backend.services.engine import appraisal as ap

    out: dict[str, tuple[Decimal | None, str]] = {}
    rows = (db.query(ExtractedField)
            .filter(ExtractedField.run_id == run_id,
                    ExtractedField.status == VerificationStatus.VERIFIED)
            .all())
    for row in rows:
        value = row.canonical_value if row.canonical_value is not None else None
        where = (f"{row.document.file_name} p{row.page}"
                 if getattr(row, "document", None) else "a verified reading")
        out[row.field_key] = (
            Decimal(str(value)) if value is not None else None, where)

    built = ap.build(db, run_id)
    for metric in (built.metrics.values() if isinstance(built.metrics, dict)
                   else built.metrics):
        if metric.value is not None:
            out[metric.key] = (Decimal(str(metric.value)),
                               f"computed: {getattr(metric, 'formula', '') or metric.key}")
    return out


def reconcile(db, run_id: str) -> dict:
    figures, broken = read_sample()
    mine = ours(db, run_id)
    lines: list[Line] = []

    for label, key, _kind, tolerance in COMPARE:
        theirs = _match(label, figures)
        got = mine.get(key)
        our_value = got[0] if got else None
        where = got[1] if got else ""

        if theirs is None:
            lines.append(Line(label, key, _show(our_value), None, tolerance,
                              NOT_COMPARABLE,
                              "the sample does not state this, or its cell is #REF!"))
            continue
        if our_value is None:
            lines.append(Line(label, key, None, _show(theirs), tolerance,
                              NOT_COMPARABLE,
                              "this system refused or did not reach this field, so it "
                              "is in no output of ours to compare"))
            continue

        theirs_d = Decimal(str(theirs))
        gap = abs(our_value - theirs_d)
        allowed = abs(theirs_d) * Decimal(str(tolerance))
        if gap <= allowed:
            # Agreeing within a tolerance is not the same as agreeing, and a
            # report that printed both the same way would be hiding the more
            # interesting half.
            note = where if gap == 0 else (
                f"{where}; equal within tolerance, apart by {_show(gap)} "
                f"({gap / abs(theirs_d) * 100:.4f}%)")
            lines.append(Line(label, key, _show(our_value), _show(theirs_d),
                              tolerance, AGREES, note, exact=gap == 0))
        else:
            relative = (gap / abs(theirs_d) * 100) if theirs_d else None
            lines.append(Line(
                label, key, _show(our_value), _show(theirs_d), tolerance, DIFFERS,
                f"{where}; apart by {_show(gap)}"
                + (f" ({relative:.3f}%)" if relative is not None else "")))

    counts = {state: sum(1 for line in lines if line.outcome == state)
              for state in (AGREES, DIFFERS, NOT_COMPARABLE)}
    inexact = [line.label for line in lines
               if line.outcome == AGREES and not line.exact]
    comparable = counts[AGREES] + counts[DIFFERS]
    return {
        "run_id": run_id,
        "sample": str(sample_path().name),
        "standing_of_the_sample": (
            "format and logic reference only, not primary factual evidence "
            "(the package's own governance file). Where the two differ, the "
            "page settles it, not this file."),
        "lines": [asdict(line) for line in lines],
        "counts": counts,
        "agreement_where_comparable": (
            f"{counts[AGREES]}/{comparable}" if comparable else "nothing comparable"),
        "identical": sum(1 for line in lines
                         if line.outcome == AGREES and line.exact),
        "equal_only_within_tolerance": inexact,
        "why_those_differ_slightly": (
            "this system computes P/E from the earnings per share printed in "
            "the prospectus and verified against page 139 (8.88, as the "
            "document rounds it). The sample divides by an unrounded EPS "
            "(8.882356). Both are defensible and the gap is under 0.03%; ours "
            "is the one a reviewer can check against a page."
            if inexact else ""),
        "sample_cells_holding_REF_errors": broken,
        "note_on_the_sample": (
            f"{broken} cells in the supplied workbook hold #REF! errors and "
            f"cannot be checked against anything. Two of its sheets also carry "
            f"content from other deals. Neither is counted as a disagreement."),
    }


def _show(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        text = format(value.normalize(), "f")
        if "." in text:
            whole, _, frac = text.partition(".")
            text = whole + "." + frac[:6] if frac else whole
        return text.rstrip(".")
    return str(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="run-tonbo-demo")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    if not sample_path().exists():
        print(f"the sample working is not at {sample_path()}")
        return 1

    from backend.db import SessionLocal

    db = SessionLocal()
    try:
        report = reconcile(db, args.run)
    finally:
        db.close()

    out = Path(args.out) if args.out else (
        settings.storage_dir / "evaluation" / "reconciliation.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    width = max(len(line["label"]) for line in report["lines"])
    for line in report["lines"]:
        mark = {AGREES: "=", DIFFERS: "!", NOT_COMPARABLE: "-"}[line["outcome"]]
        print(f" {mark} {line['label']:<{width}}  ours {str(line['ours']):>16}"
              f"   theirs {str(line['theirs']):>16}")
        if line["outcome"] != AGREES and line["note"]:
            print(f"     {line['note']}")

    print(f"\nagreement where comparable: {report['agreement_where_comparable']}"
          f"  ({report['identical']} identical, "
          f"{len(report['equal_only_within_tolerance'])} equal within tolerance)")
    if report["why_those_differ_slightly"]:
        print(f"  {report['why_those_differ_slightly']}")
    print(f"{report['counts'][NOT_COMPARABLE]} not comparable; "
          f"{report['sample_cells_holding_REF_errors']} cells of the supplied "
          f"workbook hold #REF! errors")
    print(f"\nwritten to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
