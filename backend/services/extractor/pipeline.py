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
import re
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.models import (
    Confidentiality,
    Criticality,
    Document,
    Exception_,
    ExtractedField,
    VerificationStatus,
)
from backend.services.audit import record
from backend.services.extractor import cellproof
from backend.services.extractor.contract import Extraction, build_prompt
from backend.services.extractor.field_catalogue import Catalogue, FieldSpec, load_catalogue
from backend.services.extractor.gemini import GeminiExtractor
from backend.services.extractor.router import route_field
from backend.services.extractor.verifier import GateResult, second_pass_agrees, verify
from backend.services.parser.layout import as_rows
from backend.services.parser.pdf_parser import (
    ParsedDocument,
    build_page_labels,
    invert_labels,
    load,
)
from backend.services.parser.section_map import build_section_map

log = logging.getLogger(__name__)


def may_send(llm, document: Document) -> bool:
    """Only a public document may be read by a model on another machine."""
    return (not getattr(llm, "remote", False)
            or document.confidentiality == Confidentiality.PUBLIC)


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
        """Extract every field this document is the source for.

        A field already verified from this document is left alone. One that
        failed or was not found is read again and stored as a further pass,
        so the first attempt stays on record.
        """
        if not may_send(self.llm, document):
            raise PermissionError(
                f"{document.file_name} is classified "
                f"{document.confidentiality.value}. Only public documents may be "
                f"sent to a model outside this machine.")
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
        done = {k for k, in self.db.execute(select(ExtractedField.field_key).where(
            ExtractedField.run_id == self.run_id,
            ExtractedField.document_id == document.id,
            ExtractedField.status == VerificationStatus.VERIFIED))}
        specs = [s for s in specs if s.key not in done]

        report = PassReport(self.run_id)
        for spec in specs:
            report.outcomes.append(
                self._one_field(spec, document, doc, sections, labels, inverse, report)
            )
            # Commit each reading as it is made, not the whole pass at the
            # end. A field takes tens of seconds, so a catalogue takes tens
            # of minutes, and holding one write transaction open for that
            # long had three costs. Nothing was visible until the end, so a
            # reader could not tell work from a hang. Anything that failed
            # part way -- including SQLite refusing a second writer after
            # its busy timeout -- rolled back every reading already paid
            # for. And because SQLite allows one writer at a time, an
            # unrelated request as small as recording a sign-in blocked
            # behind the pass and then failed.
            #
            # A reading is complete on its own: the field, its evidence and
            # its audit entry are written together by _one_field, so this
            # commits whole readings, never half of one. The `done` set
            # above skips fields already verified for this document, so a
            # pass that stops part way is continued by running it again.
            self.db.commit()
        self.db.commit()
        record(self.db, self.run_id, "extraction.pass_complete",
               subject=document.doc_id, payload=report.summary())
        return report

    def _fit(self, doc: ParsedDocument, route) -> list[int]:
        """Drop the least promising pages until the reader can take them.

        A page larger than the whole budget is skipped rather than taken
        first. It used to be kept because it ranked highest, and it then
        displaced every other page -- so a field whose answer sat on the
        cover was shown one truncated page of dense prose and nothing else.
        The text is truncated downstream in any case, so keeping it bought
        nothing and cost four pages that would have fitted whole.

        If nothing fits, the best page is sent on its own and truncated:
        something to read beats nothing.
        """
        limit = getattr(self.llm, "max_prompt_chars", None)
        if not limit:
            return route.pages
        ranked = route.ranked or route.pages
        kept, used = [], 0
        for p in ranked:
            size = len(as_rows(doc.page(p)))
            if used + size > limit:
                continue
            kept.append(p)
            used += size
        return sorted(kept) if kept else ranked[:1]

    def _begin(self, spec: FieldSpec, document: Document) -> int:
        """The pass number for this reading, retiring an earlier failure."""
        last = self.db.execute(select(func.max(ExtractedField.pass_index)).where(
            ExtractedField.run_id == self.run_id,
            ExtractedField.field_key == spec.key,
            ExtractedField.document_id == document.id)).scalar()
        if last:
            self.db.execute(update(Exception_).where(
                Exception_.run_id == self.run_id,
                Exception_.subject.startswith(f"{spec.key}: ")
            ).values(resolved=True))
        return (last or 0) + 1

    # ---------------------------------------------------------------- field

    def _one_field(self, spec, document, doc, sections, labels, inverse,
                   report: PassReport) -> FieldOutcome:
        route = route_field(doc, spec, sections, self._page_cache)
        pages = self._fit(doc, route)
        prompt = build_prompt(spec, _pages_text(
            doc, pages, labels, spec, getattr(self.llm, "max_prompt_chars", None)))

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
        if spec.is_numeric:
            extraction = extraction.model_copy(
                update={"value": _figure_in(extraction.value)})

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

        if second is not None:
            reader = getattr(self.llm, "second", None) or self.llm
            comparable = (_num(_figure_in(second.value)) is not None
                          if spec.is_numeric else bool(second.value))
            if second.found and comparable:
                gate.second_reader = reader.model
            elif second.found:
                gate.advisories.append(
                    f"{reader.model} read the same pages and answered "
                    f"{second.value!r}, which carries no figure to compare. The "
                    f"reading below was proved against the page and stands, but "
                    f"it is not corroborated.")
            else:
                gate.advisories.append(
                    f"{reader.model} read the same pages and found no value for "
                    f"this field. The reading below was proved against the page "
                    f"and stands, but it is not corroborated.")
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

        Returns the second reading and, if the two contradict each other, the
        sentence that explains why the field is being held.

        Only readers that can answer independently are asked twice. Reading a
        fixed source a second time returns the first answer and would dress a
        single reading up as two agreeing ones.

        A second reader that finds *nothing* is not a contradiction. The
        first reading has already been proved against the page: the sentence
        was found there, the figure was inside it, and the page's own
        headings placed it in the right cell. A reader that missed it has
        produced no evidence against any of that. Holding the field in that
        case threw away ten correct readings in the December measurement and
        protected nobody, so it is now recorded as "not corroborated" and the
        proven reading stands. A second reader that returns a *different*
        value is a real contradiction and still holds the field.
        """
        reread = prompt + (
            "\n\nRead the pages again from the beginning and report what you "
            "find. Do not rely on any earlier answer."
        )
        reader = getattr(self.llm, "second", None) or self.llm
        try:
            reply = reader.extract(reread, temperature=0.0, key=spec.key)
        except Exception as exc:  # noqa: BLE001
            log.warning("second pass unavailable for %s: %s", spec.key, exc)
            return None, None        # one verified reading stands rather than none
        report.calls += 1
        report.cached += int(reply.cached)
        other = reply.extraction

        if not other.found:
            return other, None      # no evidence against a proven reading

        # The re-read is narrowed exactly as the first reading was. A
        # second reader that answers "Up to 12,174,046 Equity Shares" has
        # read the same figure, and comparing its sentence against the first
        # reader's number would report a contradiction that is not there.
        # Both sides are narrowed the same way. Narrowing only one of them is
        # what made a sentence and the figure inside it look like two
        # different answers.
        a = _num(_figure_in(first.value)) if spec.is_numeric else first.value
        b = (_num(_figure_in(other.value)) if spec.is_numeric
             else other.value)
        if spec.is_numeric and (a is None or b is None):
            # One of the two cannot be reduced to a figure, so there is
            # nothing to compare and no disagreement to report.
            #
            # `b is None`: the second reader answered, but not with a figure.
            #
            # `a is None`: the *first* reading is a sentence holding more than
            # one figure, which `_figure_in` rightly refuses to guess between.
            # "57,282,100 Equity Shares bearing face value of Rs 2 each" holds
            # both 57,282,100 and 2, so it comes back whole and `_num` cannot
            # parse it -- while the second reader's value was narrowed before
            # the comparison. The two sides were prepared differently, and the
            # mismatch that caused was reported as a contradiction between the
            # readers. It was ours. Post-issue share capital was refused this
            # way in the December measurement with both readers correct.
            #
            # Either way the first reading has already been proved against the
            # page by the gate, so it stands, uncorroborated.
            return other, None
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
            model_name=self.llm.model, pass_index=self._begin(spec, document),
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
            pass_index=self._begin(spec, document),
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
            pass_index=self._begin(spec, document),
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


def _pages_text(doc: ParsedDocument, pages: list[int], labels: dict[int, int],
                spec: FieldSpec | None = None, limit: int | None = None) -> str:
    """The routed pages, each headed by the number printed on it.

    Listing each page's dated columns here -- worked out from its own
    headings, by the same code the gate uses -- was tried and measured, and
    it made the readings worse: shown the list, the reader picked the wrong
    column more often than when left to read the table itself. Coverage fell
    from 29 of 46 to 18 of 31 before the run ran out of quota. The helper
    that finds the columns stays, because the gate uses it; telling the
    reader about them does not.
    """
    out = []
    for p in pages:
        text = as_rows(doc.page(p))
        if limit and len(text) > limit:
            text = _window(text, spec, limit)
        out.append(f"\n===== PAGE {labels.get(p, p)} =====\n{text}")
    return "".join(out)


def _window(text: str, spec: FieldSpec | None, limit: int) -> str:
    """The part of one very long page, such as a newspaper's, worth reading."""
    low = text.lower()
    hits = [low.find(w.lower()) for w in [*(spec.locate if spec else []),
                                          spec.label if spec else ""] if w]
    hits = [h for h in hits if h >= 0]
    start = max(0, (min(hits) if hits else 0) - limit // 4)
    return text[start:start + limit]


def _figure_in(value: str | None) -> str | None:
    """"Up to 12,174,046 Equity Shares" holds one figure; return that figure.

    Nothing is guessed: with two figures, or none, the text is left as it is
    and the gate decides. The gate still has to find the figure on the page.
    """
    if value is None:
        return None
    found = re.findall(r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|-?\d[\d,]*(?:\.\d+)?", value)
    return found[0] if len(found) == 1 else value


def _num(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).replace(",", "").replace("\u20b9", "").strip()
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return float(text)
    except ValueError:
        return None
