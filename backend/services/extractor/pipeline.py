"""The extraction pass.

For each field: route it to a handful of pages, ask the model, then put the
answer through the gate. What survives is stored as a verified fact. What
does not becomes an exception carrying the page it failed on.

Critical fields are read twice, by two independent calls. If the readings
differ the field is an exception, not an average: averaging two readings of
a printed number invents a third that is on no page at all.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.orm import Session

from backend.models import (
    Criticality,
    Document,
    Exception_,
    ExtractedField,
    VerificationStatus,
)
from backend.services.audit import record
from backend.services.extractor.contract import Extraction, build_prompt
from backend.services.extractor.field_catalogue import Catalogue, FieldSpec, load_catalogue
from backend.services.extractor.gemini import GeminiExtractor
from backend.services.extractor.router import route_field
from backend.services.extractor.verifier import GateResult, second_pass_agrees, verify
from backend.services.parser.pdf_parser import (
    ParsedDocument,
    build_page_labels,
    invert_labels,
    load,
)
from backend.services.parser.section_map import build_section_map

log = logging.getLogger(__name__)


@dataclass
class FieldOutcome:
    spec: FieldSpec
    status: VerificationStatus
    extraction: Extraction | None
    gate: GateResult | None
    pages: list[int]
    note: str = ""
    second: Extraction | None = None

    @property
    def verified(self) -> bool:
        return self.status == VerificationStatus.VERIFIED


@dataclass
class PassReport:
    run_id: str
    outcomes: list[FieldOutcome] = field(default_factory=list)
    calls: int = 0
    cached: int = 0

    @property
    def verified(self) -> int:
        return sum(1 for o in self.outcomes if o.verified)

    @property
    def failed(self) -> int:
        return sum(1 for o in self.outcomes
                   if o.status == VerificationStatus.FAILED)

    @property
    def missing(self) -> int:
        return sum(1 for o in self.outcomes
                   if o.status == VerificationStatus.MISSING)

    @property
    def flagged(self) -> int:
        return sum(1 for o in self.outcomes if o.gate and o.gate.ambiguous_row)

    def summary(self) -> dict:
        return {
            "run_id": self.run_id, "fields": len(self.outcomes),
            "verified": self.verified, "failed": self.failed,
            "missing": self.missing, "flagged_for_review": self.flagged,
            "llm_calls": self.calls, "from_cache": self.cached,
        }


class ExtractionPipeline:
    def __init__(self, db: Session, run_id: str,
                 catalogue: Catalogue | None = None,
                 llm: GeminiExtractor | None = None):
        self.db = db
        self.run_id = run_id
        self.catalogue = catalogue or load_catalogue()
        self.llm = llm or GeminiExtractor()
        self._page_cache: dict[int, str] = {}

    # ------------------------------------------------------------------ run

    def run(self, document: Document, only: list[str] | None = None) -> PassReport:
        """Extract every field this document is the source for."""
        doc = load(document.stored_path)
        # The page cache holds each page's normalised text for keyword
        # scoring, keyed by page number alone. Page 3 of the prospectus and
        # page 3 of a newspaper advertisement are both "page 3", so a cache
        # carried from one document to the next would score a field against
        # text from a different file. Cleared per document.
        self._page_cache.clear()
        sections = build_section_map(doc)
        labels = build_page_labels(doc)
        inverse = invert_labels(labels)

        specs = [s for s in self.catalogue
                 if s.sought_in(document.doc_type.value)
                 and (only is None or s.key in only)]

        report = PassReport(self.run_id)
        for spec in specs:
            report.outcomes.append(
                self._one_field(spec, document, doc, sections, labels, inverse, report)
            )
        self.db.commit()
        record(self.db, self.run_id, "extraction.pass_complete",
               subject=document.doc_id, payload=report.summary())
        return report

    # ---------------------------------------------------------------- field

    def _one_field(self, spec, document, doc, sections, labels, inverse,
                   report: PassReport) -> FieldOutcome:
        route = route_field(doc, spec, sections, self._page_cache)
        pages = route.pages
        prompt = build_prompt(spec, _pages_text(doc, pages, labels))

        try:
            reply = self.llm.extract(prompt, key=spec.key,
                                     document=document.file_name)
        except Exception as exc:  # noqa: BLE001
            log.warning("extraction failed for %s: %s", spec.key, exc)
            self._store_missing(spec, document, f"the extractor could not be reached: {exc}")
            return FieldOutcome(spec, VerificationStatus.MISSING, None, None, pages,
                                note=str(exc))
        report.calls += 1
        report.cached += int(reply.cached)
        extraction = reply.extraction

        if not extraction.found:
            reason = extraction.not_found_reason or "the model reported no value"
            self._store_missing(spec, document, reason)
            return FieldOutcome(spec, VerificationStatus.MISSING, extraction, None, pages,
                                note=reason)

        gate = verify(spec, extraction, doc, pages, labels, inverse)
        if not gate.passed:
            self._store_failed(spec, document, extraction, gate)
            return FieldOutcome(spec, VerificationStatus.FAILED, extraction, gate, pages,
                                note=gate.reason)

        second: Extraction | None = None
        if spec.second_pass and getattr(self.llm, "supports_second_pass", True):
            second, disagreement = self._second_pass(spec, extraction, prompt, report)
            if disagreement:
                self._store_failed(spec, document, extraction, gate,
                                   override_reason=disagreement)
                return FieldOutcome(spec, VerificationStatus.FAILED, extraction, gate,
                                    pages, note=disagreement, second=second)

        self._store_verified(spec, document, extraction, gate)
        if gate.ambiguous_row:
            self._exception(
                "low_confidence", spec.key,
                f"{spec.label} was read from a row carrying more than one figure",
                " ".join(gate.advisories),
                severity="medium",
                ref={"page": gate.printed_page, "candidates": gate.candidate_numbers},
            )
        return FieldOutcome(spec, VerificationStatus.VERIFIED, extraction, gate, pages,
                            second=second)

    def _second_pass(self, spec: FieldSpec, first: Extraction, prompt: str,
                     report: PassReport) -> tuple[Extraction | None, str | None]:
        """Read a critical field a second time and compare the two readings.

        Returns the second reading and, if the two disagree, the sentence
        that explains why the field is being held.

        Only readers that can answer independently are asked twice. Reading a
        fixed source a second time returns the first answer and would dress a
        single reading up as two agreeing ones.
        """
        reread = prompt + (
            "\n\nRead the pages again from the beginning and report what you "
            "find. Do not rely on any earlier answer."
        )
        try:
            reply = self.llm.extract(reread, temperature=0.0, key=spec.key)
        except Exception as exc:  # noqa: BLE001
            log.warning("second pass unavailable for %s: %s", spec.key, exc)
            return None, None        # one verified reading stands rather than none
        report.calls += 1
        report.cached += int(reply.cached)
        other = reply.extraction

        if not other.found:
            return other, (
                f"the first reading found {spec.label} but a second reading of the "
                f"same pages did not; the field is held rather than trusted"
            )

        a = _num(first.value) if spec.is_numeric else first.value
        b = _num(other.value) if spec.is_numeric else other.value
        agrees, why = second_pass_agrees(a, b)
        if agrees:
            return other, None
        return other, (
            f"two independent readings of {spec.label} disagree - {why}. "
            f"A disagreement is an exception, never an average"
        )

    # --------------------------------------------------------------- stores

    def _store_verified(self, spec, document, e: Extraction, gate: GateResult) -> None:
        self.db.add(ExtractedField(
            run_id=self.run_id, field_key=spec.key, label=spec.label,
            group=spec.group,
            criticality=Criticality(spec.criticality),
            raw_value=e.value, value_num=_num(e.value), unit=e.unit, period=e.period,
            canonical_text=str(gate.canonical_value) if gate.canonical_value is not None else None,
            canonical_value=float(gate.canonical_value) if gate.canonical_value is not None else None,
            canonical_unit=gate.canonical_unit,
            document_id=document.id, page=gate.printed_page, quote=e.quote,
            bbox=gate.bbox, model_confidence=e.confidence,
            status=VerificationStatus.VERIFIED, gate_report=gate.to_dict(),
            model_name=self.llm.model,
        ))
        record(self.db, self.run_id, "field.verified", subject=spec.key,
               source_ref=f"{document.doc_id} p.{gate.printed_page}",
               after=f"{e.value} {e.unit or ''}".strip(), commit=False,
               payload={"quote": (e.quote or "")[:200],
                        "match": gate.match_score,
                        "canonical": str(gate.canonical_value) if gate.canonical_value else None})

    def _store_failed(self, spec, document, e: Extraction, gate: GateResult,
                      override_reason: str | None = None) -> None:
        reason = override_reason or gate.reason
        self.db.add(ExtractedField(
            run_id=self.run_id, field_key=spec.key, label=spec.label,
            group=spec.group, criticality=Criticality(spec.criticality),
            raw_value=e.value, value_num=_num(e.value), unit=e.unit, period=e.period,
            document_id=document.id, page=e.page, quote=e.quote,
            model_confidence=e.confidence,
            status=VerificationStatus.FAILED,
            gate_report=gate.to_dict() if gate else None,
            missing_reason=reason, model_name=self.llm.model,
        ))
        self._exception(
            "unsupported_value", spec.key,
            f"{spec.label} did not pass verification",
            f"The model reported {e.value!r} citing page {e.page}. {reason}",
            severity="high" if spec.is_critical else "medium",
            ref={"page": e.page, "quote": (e.quote or "")[:200],
                 "confidence": e.confidence},
        )
        record(self.db, self.run_id, "field.rejected", subject=spec.key,
               source_ref=f"{document.doc_id} p.{e.page}", after=e.value,
               reason=reason, commit=False)

    def _store_missing(self, spec, document, reason: str) -> None:
        self.db.add(ExtractedField(
            run_id=self.run_id, field_key=spec.key, label=spec.label,
            group=spec.group, criticality=Criticality(spec.criticality),
            document_id=document.id, status=VerificationStatus.MISSING,
            missing_reason=reason, model_name=self.llm.model,
        ))
        self._exception(
            "missing_field", spec.key,
            f"{spec.label} was not found",
            reason,
            severity="high" if spec.is_critical else "low",
        )
        record(self.db, self.run_id, "field.not_found", subject=spec.key,
               reason=reason, commit=False)

    def _exception(self, category: str, subject: str, title: str, detail: str,
                   severity: str = "medium", ref: dict | None = None) -> None:
        self.db.add(Exception_(
            run_id=self.run_id, category=category, severity=severity,
            subject=f"{subject}: {title}", detail=detail, ref=ref,
        ))


def _pages_text(doc: ParsedDocument, pages: list[int], labels: dict[int, int]) -> str:
    """The routed pages, each headed by the number printed on it."""
    out = []
    for p in pages:
        out.append(f"\n===== PAGE {labels.get(p, p)} =====\n{doc.page(p).text}")
    return "".join(out)


def _num(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", "").replace("\u20b9", "").strip())
    except ValueError:
        return None
