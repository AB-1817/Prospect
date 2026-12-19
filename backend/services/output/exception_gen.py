"""The Exception Report.

This is the document that makes the rest of the output trustworthy. A note
and a working that only show what the system managed to establish would
invite a reader to assume the silence was nothing. The exception report is
where the silence is itemised: what was not found, what was found twice and
differently, what a guard refused to compute, and which policy questions were
left open.

It gathers from four places, because an exception can arise at any stage:

    the exceptions table   raised during extraction by the verification gate
    the appraisal          fields withheld because sources disagree
    the calculation engine metrics a guard refused to produce
    the policy engine      checks that did not reach a pass

Nothing here is a bug report. Every row is a question for a person, ordered
so the ones that would change a decision come first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.core import (
    Conflict,
    Criticality,
    Document,
    DocumentType,
    Exception_,
    ExtractedField,
    RunDocument,
    VerificationStatus,
)
from backend.services import claims
from backend.services.engine.appraisal import Appraisal
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.parser import ocr
from backend.services.output.excel_gen import (
    BAND,
    BODY,
    FILL_BAND,
    FILL_H1,
    H1,
    H2,
    INK,
    MUTED,
    STRONG,
    UNDERLINE,
    status_line,
)

#: Severity, and the order a reader should meet them in.
HIGH, MEDIUM, LOW = "high", "medium", "low"
_ORDER = {HIGH: 0, MEDIUM: 1, LOW: 2}

#: Document tiers a field is actually read from. A scan of one of these is a
#: hole in the appraisal; a scan of a supporting document is a smaller matter.
_MATERIAL_TYPES = (DocumentType.RHP, DocumentType.EXCHANGE,
                   DocumentType.ANCHOR, DocumentType.RATING,
                   DocumentType.POLICY)

#: Category -> what a reader should do about it.
GUIDANCE = {
    "unsourced_claim":
        "A sentence proposed for the note stated a figure that is not among "
        "the figures it cites, so it was not printed. Either cite the "
        "evidence for that figure or drop the sentence.",
    "missing_critical":
        "Read the page yourself and enter the figure, or record that the "
        "document does not contain it.",
    "missing_non_critical":
        "Enter if readily available; the appraisal stands without it.",
    "failed_verification":
        "The model offered a value the gate could not confirm on the cited "
        "page. Open the page and either confirm or discard it.",
    "conflict":
        "Two sources disagree. Choose one and record why. The system will not "
        "choose for you.",
    "ambiguous_row":
        "The figure was located in the right row of a table carrying several "
        "periods, but the column could not be resolved. Confirm which period "
        "the figure belongs to.",
    "blocked_calculation":
        "A guard refused to compute this. Supply the missing input, or accept "
        "that the measure is not available for this issue.",
    "policy_open":
        "The check did not reach a pass. It needs an input, a confirmation, or "
        "a reviewer's sign-off before the note is circulated.",
    "scanned_document":
        "The document is a scan. Text was not extracted from it and nothing in "
        "the outputs rests on it.",
    "stale_market_data":
        "The figure is a point-in-time snapshot. Confirm it is current as at "
        "the date of the note.",
    "not_yet_public":
        "The document was not public on the decision date, or its date is not "
        "recorded. It was left out of the appraisal.",
    "low_confidence":
        "The model was unsure. The figure cleared the gate, so it is in the "
        "outputs, but it is worth a second look.",
}


@dataclass
class Row:
    category: str
    severity: str
    subject: str
    detail: str
    source: str = ""
    page: int | None = None
    quote: str = ""

    @property
    def action(self) -> str:
        return GUIDANCE.get(self.category, "Review.")

    def to_dict(self) -> dict:
        return {"category": self.category, "severity": self.severity,
                "subject": self.subject, "detail": self.detail,
                "source": self.source, "page": self.page,
                "quote": self.quote, "action": self.action}


@dataclass
class ExceptionSet:
    rows: list[Row] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for row in self.rows:
            out[row.category] = out.get(row.category, 0) + 1
        return out

    @property
    def by_severity(self) -> dict[str, int]:
        out = {HIGH: 0, MEDIUM: 0, LOW: 0}
        for row in self.rows:
            out[row.severity] = out.get(row.severity, 0) + 1
        return out

    @property
    def blocking(self) -> list[Row]:
        """The ones that should stop a note from being circulated as final."""
        return [r for r in self.rows if r.severity == HIGH]

    def to_dict(self) -> dict:
        return {"rows": [r.to_dict() for r in self.rows], "counts": self.counts,
                "by_severity": self.by_severity,
                "blocking": len(self.blocking)}


def collect(db: Session, run_id: str, appraisal: Appraisal,
            ledger=None) -> ExceptionSet:
    """Every open question in one run, from all four sources.

    `ledger`, when given, adds the sentences the claim check blocked: prose
    that would have gone into the note carrying a figure nobody can source.
    """
    rows: list[Row] = []
    catalogue = load_catalogue()
    read = db.execute(
        select(ExtractedField).where(
            ExtractedField.run_id == run_id,
            ExtractedField.status.in_([VerificationStatus.FAILED,
                                       VerificationStatus.MISSING]))
        .order_by(ExtractedField.field_key, ExtractedField.id.desc())
    ).scalars().all()
    itemised = {ef.field_key for ef in read}

    # 1. raised during extraction
    for exc in db.execute(
        select(Exception_).where(Exception_.run_id == run_id,
                                 Exception_.resolved.is_(False))
        .order_by(Exception_.id)
    ).scalars().all():
        ref = exc.ref or {}
        # Section 2 lists the same reading with its gate report, so the row
        # recorded at extraction time would only repeat it.
        key = exc.subject.split(":", 1)[0]
        if key in itemised or key in appraisal.facts:
            continue
        rows.append(Row(
            category=exc.category, severity=exc.severity, subject=exc.subject,
            detail=exc.detail, source=str(ref.get("document", "")),
            page=ref.get("page"), quote=str(ref.get("quote", ""))[:300]))

    # 2. readings the gate rejected, and fields it never found
    listed: set[tuple[str, str]] = set()
    for ef in read:
        critical = ef.criticality == Criticality.CRITICAL
        settled = ef.field_key in appraisal.facts
        if ef.status == VerificationStatus.MISSING and settled:
            continue                # stated elsewhere in the case, and verified
        if (ef.field_key, ef.status.value) in listed:
            continue                # an earlier attempt at the same reading
        listed.add((ef.field_key, ef.status.value))
        if ef.status == VerificationStatus.FAILED:
            category, severity = "failed_verification", HIGH if critical else MEDIUM
            detail = (f"The model offered {ef.raw_value!r} citing page "
                      f"{ef.page}, and the gate rejected it: "
                      f"{(ef.gate_report or {}).get('failed_check') or 'second reading'}"
                      f" - {ef.missing_reason or 'see the gate report'}.")
            if settled:
                severity = LOW
                detail += (" The value in use comes from another reading that "
                           "passed.")
        else:
            category = "missing_critical" if critical else "missing_non_critical"
            severity = HIGH if critical else LOW
            detail = ef.missing_reason or "no value was found on the pages read."
        rows.append(Row(category=category, severity=severity,
                        subject=f"{ef.label} ({ef.field_key})", detail=detail,
                        source=ef.document.file_name if ef.document else "",
                        page=ef.page, quote=ef.quote or ""))

    # 3. fields withheld because sources disagree
    for conflict in db.execute(
        select(Conflict).where(Conflict.run_id == run_id,
                               Conflict.resolved.is_(False))
        .order_by(Conflict.field_key)
    ).scalars().all():
        shown = "; ".join(
            f"{c.get('value')} {c.get('unit') or ''} from {c.get('doc_name')}"
            + (f" p.{c.get('page')}" if c.get("page") else "")
            for c in (conflict.candidates or []))
        gap = (f" The values differ by {conflict.gap_pct:.4g}%."
               if conflict.gap_pct else "")
        rows.append(Row(
            category="conflict", severity=HIGH,
            subject=f"{conflict.label} ({conflict.field_key})",
            detail=(f"Sources disagree: {shown or 'see the conflicts screen'}."
                    f"{gap} The field is withheld from every output until a "
                    f"reviewer chooses."),
            source="multiple sources"))

    # a conflict may also be recorded only in the appraisal
    seen = {r.subject.split("(")[-1].rstrip(")") for r in rows
            if r.category == "conflict"}
    for key, why in sorted(appraisal.withheld.items()):
        if key in seen:
            continue
        spec = catalogue.by_key(key)
        rows.append(Row(category="conflict", severity=HIGH,
                        subject=f"{spec.label if spec else key} ({key})",
                        detail=why, source="multiple sources"))

    # and what the decision date kept out
    for key, why in sorted(appraisal.not_yet_public.items()):
        if key in itemised:
            continue
        spec = catalogue.by_key(key)
        rows.append(Row(
            category="not_yet_public",
            severity=HIGH if spec and spec.is_critical else LOW,
            subject=f"{spec.label if spec else key} ({key})", detail=why,
            source=f"decision date {appraisal.as_of}"))

    # 4. calculations a guard refused
    for metric in sorted(appraisal.blocked_metrics, key=lambda m: m.key):
        rows.append(Row(
            category="blocked_calculation", severity=MEDIUM,
            subject=metric.label or metric.key,
            detail=metric.blocked_reason or "the guard gave no reason",
            source="calculation engine"))

    # 5. policy checks that did not reach a pass
    severity_for = {"fail": HIGH, "blocked": HIGH, "conditional": MEDIUM,
                    "manual_review": MEDIUM}
    for check in appraisal.checks:
        if check.status == "pass":
            continue
        rows.append(Row(
            category="policy_open", severity=severity_for.get(check.status, MEDIUM),
            subject=f"{check.name} [{check.status.replace('_', ' ')}]",
            detail=check.reason,
            source=f"policy {appraisal.policy_version}, clause {check.clause}"))

    # 6. documents that were registered but could not be read at all
    #
    # A scan nobody could read is a gap in the appraisal, and the gap belongs
    # here rather than in a log. Without this, a reader of the note would see
    # the investment policy extract listed among the sources and reasonably
    # assume something had been read from it.
    for doc in db.execute(
        select(Document).join(RunDocument, RunDocument.document_id == Document.id)
        .where(RunDocument.run_id == run_id, Document.is_scanned.is_(True))
        .order_by(Document.doc_id)
    ).scalars().all():
        if ocr.has_words(doc.checksum_sha256):
            continue                # recognised locally, and read like any other
        rows.append(Row(
            category="unread_document",
            severity=HIGH if doc.doc_type in _MATERIAL_TYPES else MEDIUM,
            subject=f"{doc.file_name} ({doc.doc_id})",
            detail=ocr.why_unread(doc.stored_path, doc.confidentiality),
            source=f"{doc.doc_type.value}, {doc.page_count} page(s), "
                   f"classified {doc.confidentiality.value}"))

    # 5. sentences the claim check would not let into the note
    for claim in getattr(ledger, "blocked", []) or []:
        rows.append(Row(
            category="unsourced_claim", severity="medium",
            subject=f"{claim.section}: {claim.id}",
            detail=f"{claim.text} -- " + claims.reason(claim),
            source=f"written by {claim.kind}"))

    rows.sort(key=lambda r: (_ORDER.get(r.severity, 3), r.category, r.subject))
    return ExceptionSet(rows)


# ------------------------------------------------------------------ render

def generate(exceptions: ExceptionSet, appraisal: Appraisal, path: str | Path,
             *, version: int = 1, stamp: dict | None = None) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Exceptions"

    ws["A1"] = (f"Exception report — {appraisal.issuer or 'Issuer'} "
                f"(version {version})   [{status_line(stamp)}]")
    ws["A1"].font = H1
    for c in range(1, 9):
        ws.cell(row=1, column=c).fill = FILL_H1
    ws.row_dimensions[1].height = 22

    counts = exceptions.by_severity
    ws["A2"] = (f"{len(exceptions.rows)} open item(s): {counts[HIGH]} high, "
                f"{counts[MEDIUM]} medium, {counts[LOW]} low. "
                + ("No high-severity item is open; the note may be circulated "
                   "once the conditional checks are signed off."
                   if not counts[HIGH] else
                   "High-severity items are open. The note should not be "
                   "circulated as final until each is closed."))
    ws["A2"].font = STRONG if counts[HIGH] else BODY

    headers = ["Severity", "Category", "Subject", "What the system found",
               "What to do", "Source", "Page", "Quoted text"]
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=4, column=i, value=h)
        c.font = H2
        c.fill = FILL_BAND
        c.border = UNDERLINE
    for width, col in zip([11, 22, 44, 80, 68, 36, 7, 60], range(1, 9)):
        ws.column_dimensions[get_column_letter(col)].width = width

    tint = {HIGH: PatternFill("solid", fgColor="FBE4E4"),
            MEDIUM: PatternFill("solid", fgColor="FFF4E0"),
            LOW: PatternFill("solid", fgColor="EDF1F5")}
    row = 5
    for item in exceptions.rows:
        cells = [item.severity.upper(), item.category.replace("_", " "),
                 item.subject, item.detail, item.action, item.source,
                 item.page, item.quote[:300]]
        for i, value in enumerate(cells, 1):
            c = ws.cell(row=row, column=i, value=value)
            c.font = BODY
            c.alignment = Alignment(wrap_text=i in (3, 4, 5, 8), vertical="top")
        ws.cell(row=row, column=1).fill = tint[item.severity]
        ws.cell(row=row, column=1).font = Font(name="Calibri", size=9, bold=True,
                                               color=INK)
        ws.row_dimensions[row].height = 46
        row += 1

    if not exceptions.rows:
        ws.cell(row=5, column=1,
                value="No exceptions were raised in this run.").font = MUTED

    ws.freeze_panes = "A5"

    # a second sheet, so the counts can be read without scrolling
    summary = wb.create_sheet("Summary")
    summary["A1"] = "Exceptions by category"
    summary["A1"].font = H1
    for c in range(1, 4):
        summary.cell(row=1, column=c).fill = FILL_H1
    for width, col in zip([30, 12, 96], range(1, 4)):
        summary.column_dimensions[get_column_letter(col)].width = width
    for i, h in enumerate(["Category", "Count", "What it means"], 1):
        c = summary.cell(row=3, column=i, value=h)
        c.font = H2
        c.fill = FILL_BAND
        c.border = UNDERLINE
    row = 4
    for category, count in sorted(exceptions.counts.items(),
                                  key=lambda kv: -kv[1]):
        summary.cell(row=row, column=1,
                     value=category.replace("_", " ")).font = BODY
        summary.cell(row=row, column=2, value=count).font = STRONG
        note = summary.cell(row=row, column=3,
                            value=GUIDANCE.get(category, ""))
        note.font = BODY
        note.alignment = Alignment(wrap_text=True, vertical="top")
        summary.row_dimensions[row].height = 32
        row += 1
    row += 1
    summary.cell(row=row, column=1, value="Run").font = H2
    summary.cell(row=row, column=3, value=appraisal.run_id).font = BODY
    row += 1
    summary.cell(row=row, column=1, value="Generated").font = H2
    summary.cell(row=row, column=3,
                 value=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                 ).font = BODY
    row += 1
    summary.cell(row=row, column=1, value="Policy version").font = H2
    summary.cell(row=row, column=3,
                 value=f"{appraisal.policy_version} ({appraisal.policy_hash})"
                 ).font = BODY

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
