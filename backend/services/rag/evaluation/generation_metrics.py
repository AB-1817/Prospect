"""Generation metrics: whether an answer is supported, and whether its
citations point at anything.

Two of these are checkable without a judge model and without a human, which
is why they are the ones reported:

  **citation validity** -- a citation names a document and a printed page. It
  is valid when a document of that name is in the case and that page exists in
  it, and when the text the citation was built from is in fact the text of
  that page. Both are decided by re-reading the page, not by asking a model.

  **faithfulness / hallucination rate** -- computed from the grounding
  validator's report: the share of the answer's sentences whose figures all
  appear in the evidence the model was given. It catches an invented figure.
  It does not catch a fluent sentence with no figures that misreads the
  evidence; no automatic check here does, and that is said rather than
  implied.

  **abstention correctness** -- when there is no evidence, did the system say
  so instead of answering. This is the behaviour the whole subsystem is for.

A faithfulness figure measured with a model as judge is not produced here,
because this build has no judged run: saying so is more use than a number
nobody can reproduce.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.services.rag.normalization import fold


@dataclass
class CitationAudit:
    checked: int = 0
    valid: int = 0
    unknown_document: list[str] = field(default_factory=list)
    page_out_of_range: list[str] = field(default_factory=list)
    text_not_on_page: list[str] = field(default_factory=list)

    @property
    def validity(self) -> float | None:
        return (self.valid / self.checked) if self.checked else None

    def to_dict(self) -> dict:
        return {
            "citations_checked": self.checked,
            "citations_valid": self.valid,
            "citation_validity": (None if self.validity is None
                                  else round(self.validity, 4)),
            "unknown_document": self.unknown_document,
            "page_out_of_range": self.page_out_of_range,
            "text_not_on_page": self.text_not_on_page,
        }


def audit_citations(citations: list[dict], pages_by_document: dict) -> CitationAudit:
    """Check every citation against the page it claims to come from.

    `pages_by_document` maps file_name -> {pdf_page: page text}, read from the
    parsed document rather than from the index, so a chunk whose metadata
    drifted from its source is caught.

    The key is the PDF page, not the printed one. A prospectus's front matter
    is unnumbered, so the parser falls back to the PDF position there and the
    printed number is not unique: in Tonbo's RHP, printed pages 1 to 5 each
    occur twice. Checking against a printed number would compare a chunk with
    a different page that happens to share a label.
    """
    audit = CitationAudit()
    for citation in citations:
        audit.checked += 1
        name = citation.get("file_name")
        page = citation.get("pdf_page")
        where = f"{name} p{citation.get('page')} (pdf {page})"
        pages = pages_by_document.get(name)
        if pages is None:
            audit.unknown_document.append(where)
            continue
        text = pages.get(page)
        if text is None:
            audit.page_out_of_range.append(where)
            continue
        excerpt = citation.get("excerpt") or citation.get("row_label") or ""
        if excerpt:
            needle = fold(excerpt)[:60].strip()
            if needle and needle not in fold(text):
                audit.text_not_on_page.append(where)
                continue
        audit.valid += 1
    return audit


def chunk_provenance(scored: list, pages_by_document: dict) -> dict:
    """Does every retrieved chunk's text actually come from the page it names.

    Stronger than the citation check and cheap to run: it is the retrieval
    equivalent of the extraction gate's "the quote must be on the page".
    """
    checked = valid = 0
    offenders: list[str] = []
    for result in scored:
        chunk = result.chunk
        checked += 1
        pages = pages_by_document.get(chunk.file_name) or {}
        text = pages.get(chunk.pdf_page)
        if text is None:
            offenders.append(f"{chunk.chunk_id}: pdf page {chunk.pdf_page} not found")
            continue
        # A chunk repeats its table headings and carries a section stamp that
        # the chunker added, so the body is compared line by line rather than
        # whole, and the stamp is not treated as a claim about the page.
        body = [fold(line) for line in chunk.text.splitlines()
                if len(line.strip()) > 25 and not line.strip().startswith("[")]
        page = fold(text)
        if body and not any(line in page for line in body):
            offenders.append(
                f"{chunk.chunk_id}: no line of it is on pdf page {chunk.pdf_page}")
            continue
        valid += 1
    return {
        "chunks_checked": checked,
        "chunks_on_their_stated_page": valid,
        "provenance_rate": round(valid / checked, 4) if checked else None,
        "offenders": offenders[:20],
    }


@dataclass
class GenerationScore:
    answered: int = 0
    abstained: int = 0
    sentences: int = 0
    supported_sentences: int = 0
    unsupported_sentences: int = 0
    answers_with_a_removed_sentence: int = 0
    abstained_with_evidence: list[str] = field(default_factory=list)
    answered_without_evidence: list[str] = field(default_factory=list)
    states: dict = field(default_factory=dict)
    #: A reader that errored is not an answer. Counted, because the first run
    #: of this harness reported 12 "answers" that were in fact 12 failed
    #: requests, and the report showed faithfulness as null with no reason.
    reader_failures: list[str] = field(default_factory=list)

    @property
    def faithfulness(self) -> float | None:
        total = self.supported_sentences + self.unsupported_sentences
        return (self.supported_sentences / total) if total else None

    @property
    def hallucination_rate(self) -> float | None:
        total = self.supported_sentences + self.unsupported_sentences
        return (self.unsupported_sentences / total) if total else None

    def to_dict(self) -> dict:
        return {
            "answered": self.answered,
            "abstained": self.abstained,
            "states": self.states,
            "sentences_checked": self.sentences,
            "sentences_supported": self.supported_sentences,
            "sentences_unsupported": self.unsupported_sentences,
            "faithfulness": (None if self.faithfulness is None
                             else round(self.faithfulness, 4)),
            "hallucination_rate": (None if self.hallucination_rate is None
                                   else round(self.hallucination_rate, 4)),
            "answers_with_a_removed_sentence": self.answers_with_a_removed_sentence,
            "reader_failures": len(self.reader_failures),
            "reader_failure_cases": self.reader_failures[:10],
            "abstained_although_evidence_was_found": self.abstained_with_evidence,
            "answered_although_nothing_was_found": self.answered_without_evidence,
            "note": ("faithfulness here is the share of sentences whose "
                     "figures all appear in the evidence given. It catches an "
                     "invented figure. It does not catch a fluent sentence "
                     "that misreads the evidence without stating a figure."),
        }


def score_generation(answers: list[tuple[str, dict]]) -> GenerationScore:
    """`answers` is a list of (case_id, the answer payload as the API returns it)."""
    out = GenerationScore()
    for case_id, payload in answers:
        state = payload.get("state", "unknown")
        out.states[state] = out.states.get(state, 0) + 1
        evidence = payload.get("citations") or []
        if payload.get("mode") == "abstained":
            out.abstained += 1
            if evidence:
                out.abstained_with_evidence.append(case_id)
        else:
            out.answered += 1
            if not evidence:
                out.answered_without_evidence.append(case_id)
        if any("reader could not be reached" in w
               for w in payload.get("warnings") or []):
            out.reader_failures.append(case_id)
        grounding = payload.get("grounding")
        if grounding:
            out.supported_sentences += grounding.get("supported", 0)
            out.unsupported_sentences += grounding.get("unsupported", 0)
            out.sentences += (grounding.get("supported", 0)
                              + grounding.get("unsupported", 0))
        if payload.get("removed_sentences"):
            out.answers_with_a_removed_sentence += 1
    return out
