"""The IC note, the exception report, and the release gate."""

from __future__ import annotations

import csv
from decimal import Decimal

import openpyxl
import pytest
from docx import Document as DocxDocument

from backend.models.core import (
    Conflict,
    Criticality,
    Document,
    DocumentType,
    Exception_,
    ExtractedField,
    OutputVersion,
    VerificationStatus,
)
from backend.services import audit
from backend.services.engine import appraisal as ap
from backend.services.exposure import read_exposure
from backend.services.output import (
    audit_export,
    exception_gen,
    excel_gen,
    release,
    word_gen,
)
from backend.services.output.reconciler import NotReconciled
from backend.tests.conftest import RUN

EXPOSURE_DECK = ("data/sources/03_Redacted_Internal_Data/"
                 "Capital Market Exposure as on Sep 2026.pptx")


def _text(path) -> str:
    doc = DocxDocument(path)
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(c.text for c in row.cells)
    return "\n".join(parts)


@pytest.fixture
def appraisal(tonbo_full):
    return ap.build(tonbo_full, RUN, model_name="gemini-3.8-flash")


# ------------------------------------------------------------- IC note

def test_the_note_states_the_case_figures(appraisal, tmp_path):
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert "Tonbo Imaging India Limited" in body
    assert "Rs 852.18 Cr" in body          # issue size at the cap
    assert "Rs 4,009.75 Cr" in body        # post-issue market capitalisation
    assert "78.83x" in body                # P/E at the cap
    assert "85.44%" in body                # free float
    assert "Rs 665.00" in body             # stop-loss trigger


def test_every_material_figure_carries_a_reference_marker(appraisal, tmp_path):
    path = word_gen.generate(appraisal, tmp_path / "note.docx")
    body = _text(path)
    note = word_gen.ICNote(appraisal)
    note.build(tmp_path / "again.docx")
    assert len(note.sources) >= 20, "most facts should have produced a citation"
    # every marker in the body must resolve in the register
    import re
    markers = {int(m) for m in re.findall(r"\[(\d+)\]", body)}
    assert markers, "no reference markers were written"
    assert max(markers) <= len(note.sources)


def test_the_source_register_names_document_page_and_quote(appraisal, tmp_path):
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert "Source register" in body
    assert "Tonbo imaging India limited RHP.pdf" in body
    assert "Profit for the year 508.80" in body
    assert "329" in body


def test_the_recommendation_ships_empty(appraisal, tmp_path):
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert "This section is intentionally empty." in body
    assert "does not make, approve or execute the decision" in body
    for role in ["Proposed by", "Checked by", "Recommended by", "Approved by"]:
        assert role in body
    # and nothing that reads as a verdict
    lowered = body.lower()
    for verdict in ["we recommend subscribing", "we recommend the committee",
                   "our recommendation is to"]:
        assert verdict not in lowered


def test_the_three_provenance_labels_all_appear(appraisal, tmp_path):
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert "EXTRACTED FACT" in body
    assert "SYSTEM CALCULATION" in body
    assert "AI DRAFT" in body


def test_an_ai_draft_is_labelled_and_marked_for_review(appraisal, tmp_path):
    path = word_gen.generate(
        appraisal, tmp_path / "note.docx",
        narrative={"business_overview": "The company designs thermal imaging "
                                        "systems for defence customers."})
    body = _text(path)
    assert "[AI DRAFT] The company designs thermal imaging" in body
    assert "Requires analyst review before circulation." in body


def test_a_section_with_nothing_to_say_is_not_filled_with_invention(
        appraisal, tmp_path):
    """Sections are written from claims now, so the wording moved with them."""
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert "Nothing in this run supports a sentence here" in body
    assert "left for an analyst" in body


def test_a_narrative_section_is_written_from_the_verified_record(
        appraisal, tmp_path):
    """The sections used to ship empty. They now carry sourced sentences."""
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert "Tonbo Imaging India Limited" in body
    assert "12,174,046 equity shares" in body


def test_a_sentence_with_an_unsourceable_figure_never_reaches_the_note(
        appraisal, tmp_path):
    """The adversarial case, end to end: plausible prose, invented number."""
    body = _text(word_gen.generate(
        appraisal, tmp_path / "note.docx",
        narrative={"risks": "The order book stands at 1,250 crore."}))
    assert "1,250 crore" not in body
    assert "withheld from the sections above" in body


def test_an_absent_field_is_named_rather_than_omitted(appraisal, tmp_path):
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert word_gen.NOT_AVAILABLE_CRITICAL in body
    assert "Registrar" in body, "the row stays, with its value marked absent"


def test_the_stub_period_loss_is_put_in_front_of_the_reader(appraisal, tmp_path):
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert "stub period to Q1 FY2027 shows a loss" in body
    assert "Rs 17.74 Cr" in body


def test_the_note_stamps_the_policy_version(appraisal, tmp_path):
    body = _text(word_gen.generate(appraisal, tmp_path / "note.docx"))
    assert appraisal.policy_version in body
    assert appraisal.policy_hash in body


def test_a_withheld_field_is_declared_in_the_note(tonbo_full, tmp_path):
    tonbo_full.add(Conflict(run_id=RUN, field_key="pat_fy26",
                            label="Profit after tax, FY2026",
                            candidates=[], resolved=False))
    tonbo_full.commit()
    built = ap.build(tonbo_full, RUN)
    body = _text(word_gen.generate(built, tmp_path / "note.docx"))
    assert "withheld because sources disagree" in body
    assert "pat_fy26" in body


def test_the_exposure_advisory_travels_into_the_note(tonbo_full, tmp_path,
                                                    sources, exposure_deck):
    expo = read_exposure(exposure_deck)
    built = ap.build(tonbo_full, RUN, exposure=expo)
    body = _text(word_gen.generate(built, tmp_path / "note.docx"))
    assert "902.71" in body
    assert "net worth is not stated on the slide" in body


# --------------------------------------------------------- exceptions

def test_an_open_conflict_is_a_high_severity_exception(tonbo_full, tmp_path):
    tonbo_full.add(Conflict(
        run_id=RUN, field_key="offer_for_sale_shares",
        label="Offer for sale shares",
        candidates=[{"value": "12174046", "doc_name": "RHP", "page": 106},
                    {"value": "12172800", "doc_name": "Price band ad",
                     "page": 1}],
        gap_pct=0.0102, resolved=False))
    tonbo_full.commit()
    built = ap.build(tonbo_full, RUN)
    found = exception_gen.collect(tonbo_full, RUN, built)

    conflicts = [r for r in found.rows if r.category == "conflict"]
    assert len(conflicts) == 1
    assert conflicts[0].severity == exception_gen.HIGH
    assert "12174046" in conflicts[0].detail and "12172800" in conflicts[0].detail
    assert "will not choose for you" in conflicts[0].action
    assert found.blocking


def test_a_rejected_reading_becomes_an_exception(tonbo_full):
    doc = tonbo_full.query(Document).filter_by(doc_type=DocumentType.RHP).one()
    tonbo_full.add(ExtractedField(
        run_id=RUN, field_key="ebitda_fy26", label="EBITDA, FY2026",
        criticality=Criticality.CRITICAL, raw_value="1234.5", page=300,
        quote="a sentence that is not on page 300", document_id=doc.id,
        status=VerificationStatus.FAILED,
        gate_report={"failed_check": "quote_on_page"}))
    tonbo_full.commit()
    built = ap.build(tonbo_full, RUN)
    found = exception_gen.collect(tonbo_full, RUN, built)

    row = next(r for r in found.rows if r.category == "failed_verification")
    assert row.severity == exception_gen.HIGH
    assert "quote_on_page" in row.detail
    assert row.page == 300


def test_blocked_metrics_and_open_checks_are_itemised(appraisal, tonbo_full):
    found = exception_gen.collect(tonbo_full, RUN, appraisal)
    assert found.counts["blocked_calculation"] >= 1
    assert found.counts["policy_open"] >= 1
    # every check that is not a pass must appear exactly once
    not_passed = [c for c in appraisal.checks if c.status != "pass"]
    policy_rows = [r for r in found.rows if r.category == "policy_open"]
    assert len(policy_rows) == len(not_passed)


def test_every_exception_tells_the_reader_what_to_do(appraisal, tonbo_full):
    found = exception_gen.collect(tonbo_full, RUN, appraisal)
    for row in found.rows:
        assert row.action and row.action != "Review.", (
            f"{row.category} has no guidance written for it")


def test_the_exception_report_sorts_the_worst_first(tonbo_full, tmp_path):
    tonbo_full.add(Conflict(run_id=RUN, field_key="face_value",
                            label="Face value", candidates=[], resolved=False))
    tonbo_full.add(Exception_(run_id=RUN, category="low_confidence",
                              severity="low", subject="lot_size",
                              detail="the model was unsure"))
    tonbo_full.commit()
    built = ap.build(tonbo_full, RUN)
    found = exception_gen.collect(tonbo_full, RUN, built)
    severities = [r.severity for r in found.rows]
    assert severities == sorted(severities,
                                key=lambda s: exception_gen._ORDER[s])

    path = exception_gen.generate(found, built, tmp_path / "exc.xlsx")
    ws = openpyxl.load_workbook(path)["Exceptions"]
    assert ws["A5"].value == "HIGH"
    assert "High-severity items are open" in ws["A2"].value


def test_a_clean_run_says_so(appraisal, tmp_path):
    empty = exception_gen.ExceptionSet([])
    path = exception_gen.generate(empty, appraisal, tmp_path / "exc.xlsx")
    ws = openpyxl.load_workbook(path)["Exceptions"]
    assert "No exceptions were raised" in ws["A5"].value
    assert "may be circulated" in ws["A2"].value


# ------------------------------------------------------------- release

def test_a_release_writes_four_documents_and_records_each(tonbo_full):
    result = release.release(tonbo_full, RUN, reviewer="A. Reviewer",
                             model_name="gemini-3.8-flash")
    assert result.ok
    assert set(result.files) == {"working", "ic_note", "exceptions", "audit"}
    for path in result.files.values():
        assert __import__("pathlib").Path(path).exists()

    rows = tonbo_full.query(OutputVersion).filter_by(run_id=RUN).all()
    assert {r.kind for r in rows} == {"working", "ic_note", "exceptions",
                                      "audit"}
    for row in rows:
        assert len(row.checksum_sha256) == 64
        assert row.policy_hash == result.appraisal.policy_hash


def test_a_release_leaves_an_intact_audit_chain(tonbo_full):
    result = release.release(tonbo_full, RUN)
    assert result.audit_chain["intact"] is True
    assert result.audit_chain["events"] >= 4

    with open(result.files["audit"], encoding="utf-8") as fh:
        head = [next(fh) for _ in range(3)]
    assert "Chain integrity: INTACT" in "".join(head)

    with open(result.files["audit"], encoding="utf-8") as fh:
        rows = list(csv.DictReader(
            line for line in fh if not line.startswith("#")))
    assert len(rows) == result.audit_chain["events"]
    assert all(len(r["entry_hash"]) == 64 for r in rows)
    actions = {r["action"] for r in rows}
    assert "output.release_started" in actions
    assert "output.generated" in actions


def test_regenerating_creates_a_second_version_and_keeps_the_first(tonbo_full):
    first = release.release(tonbo_full, RUN)
    second = release.release(tonbo_full, RUN)
    assert second.versions["working"] == 2
    assert first.files["working"] != second.files["working"]
    assert __import__("pathlib").Path(first.files["working"]).exists()


def test_a_divergent_workbook_is_not_released(tonbo_full, monkeypatch):
    """The gate that gives the numerical-accuracy claim its teeth."""
    real = excel_gen.generate

    def sabotage(appraisal, path, **kwargs):
        built = real(appraisal, path, **kwargs)
        wb = openpyxl.load_workbook(path)
        wb["IPO Summary"]["B21"] = "=1+1"      # market capitalisation
        wb.save(path)
        return built

    monkeypatch.setattr(excel_gen, "generate", sabotage)
    with pytest.raises(NotReconciled):
        release.release(tonbo_full, RUN)

    rows = tonbo_full.query(OutputVersion).filter_by(run_id=RUN).all()
    assert [r.kind for r in rows] == ["working"], (
        "nothing after the working may be written once it fails to reconcile")
    assert rows[0].reconciled is False
    assert rows[0].reconcile_report["status"] == "divergent"

    actions = [e.action for e in audit_events(tonbo_full)]
    assert "output.release_refused" in actions
    assert "output.generated" not in actions


def audit_events(db):
    from sqlalchemy import select

    from backend.models.core import AuditEvent
    return db.execute(select(AuditEvent).where(AuditEvent.run_id == RUN)
                      .order_by(AuditEvent.seq)).scalars().all()


def test_the_audit_export_reports_a_broken_chain(tonbo_full, tmp_path):
    audit.record(tonbo_full, RUN, "run.started")
    audit.record(tonbo_full, RUN, "documents.ingested")
    audit.record(tonbo_full, RUN, "extraction.finished")

    events = audit_events(tonbo_full)
    events[1].reason = "edited after the fact"
    tonbo_full.commit()

    report = audit_export.generate(tonbo_full, RUN, tmp_path / "audit.csv")
    assert report["intact"] is False
    assert report["broken_at"] == 2
    with open(tmp_path / "audit.csv", encoding="utf-8") as fh:
        assert "Chain integrity: BROKEN" in fh.readline() + fh.readline()


def test_an_unreadable_scan_is_raised_as_an_exception(tonbo_full):
    """A document nobody could read is a gap, and the report must say so.

    Without this, a reader would see the investment policy extract listed
    among the sources and reasonably assume something was read from it.
    """
    from backend.models.core import (
        Confidentiality,
        Document,
        DocumentType,
        RunDocument,
    )
    from backend.services.engine import appraisal as appraisal_mod
    from backend.services.output import exception_gen

    doc = Document(
        doc_id="POLICY-001", file_name="Equity_Investments_IPO_Extract.pdf",
        stored_path="data/sources/03_Redacted_Internal_Data/"
                    "Equity_Investments_IPO_Extract.pdf",
        doc_type=DocumentType.POLICY, confidentiality=Confidentiality.CONFIDENTIAL,
        checksum_sha256="d" * 64, page_count=13, is_scanned=True)
    tonbo_full.add(doc)
    tonbo_full.flush()
    tonbo_full.add(RunDocument(run_id=RUN, document_id=doc.id))
    tonbo_full.commit()

    ap = appraisal_mod.build(tonbo_full, RUN)
    found = exception_gen.collect(tonbo_full, RUN, ap)
    row = next(r for r in found.rows if r.category == "unread_document")
    assert "POLICY-001" in row.subject
    assert "classified confidential" in row.source
    assert "no extractable text" in row.detail
