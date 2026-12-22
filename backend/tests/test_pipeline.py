"""The extraction pass, end to end, against the real RHP.

A stub stands in for the model so the behaviour under test is the
pipeline's, not the provider's: what it stores when a claim is true, what it
stores when the claim is false, and what it refuses either way.
"""

import pytest

from backend.models import (
    Document,
    DocumentType,
    Exception_,
    ExtractedField,
    VerificationStatus,
)
from backend.services.extractor.contract import Extraction
from backend.services.extractor.gemini import LlmReply
from backend.services.extractor.pipeline import ExtractionPipeline

RHP = "data/sources/02_Public_Input_Data/Tonbo imaging India limited RHP.pdf"
RUN = "pipeline-test"

TRUE_PAT = Extraction(found=True, value="508.80", unit="INR_MILLION", period="FY2026",
                      page=329, quote="Profit for the year 508.80", confidence=0.95)


class StubModel:
    """Answers with whatever the test hands it."""

    model = "stub"
    supports_second_pass = True

    def __init__(self, answers: dict[str, Extraction], default: Extraction | None = None):
        self.answers = answers
        self.default = default or Extraction(
            found=False, confidence=0.0, not_found_reason="not on these pages")
        self.prompts: list[str] = []

    def extract(self, prompt: str, temperature: float = 0.0, attempts: int = 1,
                key: str | None = None, document: str = "") -> LlmReply:
        self.prompts.append(prompt)
        for needle, answer in self.answers.items():
            if needle in prompt:
                return LlmReply(answer, False, self.model, {})
        return LlmReply(self.default, False, self.model, {})


class SecondReader(StubModel):
    """Answers the first read one way and the re-read another."""

    #: `second` on a reader means the other model in the chain, so the
    #: re-read answer is not called that.
    def __init__(self, first: Extraction, reread: Extraction):
        super().__init__({})
        self.first, self.reread = first, reread

    def extract(self, prompt: str, temperature: float = 0.0, attempts: int = 1,
                key: str | None = None, document: str = "") -> LlmReply:
        self.prompts.append(prompt)
        again = "Do not rely on any earlier answer" in prompt
        return LlmReply(self.reread if again else self.first, False,
                        self.model, {})


@pytest.fixture
def rhp_doc(db):
    doc = Document(
        doc_id="RHP-001", file_name="rhp.pdf", stored_path=RHP,
        doc_type=DocumentType.RHP, checksum_sha256="x" * 64, page_count=554,
    )
    db.add(doc)
    db.commit()
    return doc


def run_with(db, doc, answers, only, default=None):
    llm = StubModel(answers, default)
    pipe = ExtractionPipeline(db, RUN, llm=llm)
    return pipe.run(doc, only=only), llm


class TestATrueClaim:
    def test_it_is_stored_as_verified(self, db, rhp_doc):
        report, _ = run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT},
                             only=["pat_fy26"])
        assert report.verified == 1

        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.status == VerificationStatus.VERIFIED
        assert row.raw_value == "508.80"

    def test_it_is_converted_to_the_canonical_unit(self, db, rhp_doc):
        run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT}, only=["pat_fy26"])
        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.canonical_value == pytest.approx(50.88)
        assert row.canonical_unit == "INR_CRORE"

    def test_it_keeps_the_page_and_the_box(self, db, rhp_doc):
        run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT}, only=["pat_fy26"])
        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.page == 329 and row.bbox and row.quote

    def test_the_gate_report_is_kept_with_it(self, db, rhp_doc):
        run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT}, only=["pat_fy26"])
        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.gate_report["passed"] is True
        assert any(c["name"] == "quote_on_page" for c in row.gate_report["checks"])


class TestAFalseClaim:
    """A confident claim that cannot be supported must not become a fact."""

    INVENTED = Extraction(found=True, value="508.80", unit="INR_MILLION",
                          period="FY2026", page=329, confidence=0.99,
                          quote="PAT for fiscal 2026 stood at 508.80 million")

    def test_it_is_not_stored_as_verified(self, db, rhp_doc):
        report, _ = run_with(db, rhp_doc, {"Profit after tax, FY2026": self.INVENTED},
                             only=["pat_fy26"])
        assert report.verified == 0 and report.failed == 1

        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.status == VerificationStatus.FAILED

    def test_it_raises_an_exception_carrying_the_page(self, db, rhp_doc):
        run_with(db, rhp_doc, {"Profit after tax, FY2026": self.INVENTED}, only=["pat_fy26"])
        exc = db.query(Exception_).filter_by(category="unsupported_value").one()
        assert exc.severity == "high"          # pat_fy26 is a critical field
        assert exc.ref["page"] == 329

    def test_a_rejected_value_has_no_canonical_form(self, db, rhp_doc):
        run_with(db, rhp_doc, {"Profit after tax, FY2026": self.INVENTED}, only=["pat_fy26"])
        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.canonical_value is None


class TestNotFound:
    def test_nothing_is_invented(self, db, rhp_doc):
        report, _ = run_with(db, rhp_doc, {}, only=["pat_fy26"])
        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.status == VerificationStatus.MISSING
        assert row.raw_value is None and row.canonical_value is None

    def test_a_missing_critical_field_is_raised_high(self, db, rhp_doc):
        run_with(db, rhp_doc, {}, only=["pat_fy26"])
        exc = db.query(Exception_).filter_by(category="missing_field").one()
        assert exc.severity == "high"

    def test_a_missing_optional_field_is_raised_low(self, db, rhp_doc):
        run_with(db, rhp_doc, {}, only=["lead_managers"])
        exc = db.query(Exception_).filter_by(category="missing_field").one()
        assert exc.severity == "low"


class TestSecondPass:
    """Critical fields are read twice. Disagreement is an exception."""

    def test_a_critical_field_is_read_twice(self, db, rhp_doc):
        _, llm = run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT},
                          only=["pat_fy26"])
        assert len(llm.prompts) == 2
        assert "Do not rely on any earlier answer" in llm.prompts[1]

    def test_an_optional_field_is_read_once(self, db, rhp_doc):
        _, llm = run_with(db, rhp_doc, {}, only=["lead_managers"])
        assert len(llm.prompts) == 1

    def test_a_contradicting_second_reading_holds_the_field(self, db, rhp_doc):
        """Two values, one page. The system holds rather than picking."""
        other = TRUE_PAT.model_copy(update={"value": "727.57"})
        llm = SecondReader(TRUE_PAT, other)
        report = ExtractionPipeline(db, RUN, llm=llm).run(rhp_doc, only=["pat_fy26"])
        assert report.failed == 1
        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.status == VerificationStatus.FAILED
        assert "disagree" in row.missing_reason

    def test_a_silent_second_reading_does_not_overturn_a_proven_one(
            self, db, rhp_doc):
        """Finding nothing is not evidence against a reading proved on the page.

        The first reading cleared every check: the sentence was on the cited
        page, the figure was inside it, and the page's own column heading put
        it in the FY2026 column. A second reader that missed it has produced
        no evidence against any of that. Holding the field here threw away
        ten correct readings in the December measurement.
        """
        nothing = Extraction(found=False, confidence=0.0,
                             not_found_reason="not on these pages")
        llm = SecondReader(TRUE_PAT, nothing)
        report = ExtractionPipeline(db, RUN, llm=llm).run(rhp_doc, only=["pat_fy26"])
        assert report.verified == 1

        row = db.query(ExtractedField).filter_by(field_key="pat_fy26").one()
        assert row.status == VerificationStatus.VERIFIED
        assert row.gate_report["second_reader"] is None, (
            "it was not corroborated, so no corroborating model is named")
        assert any("not corroborated" in a for a in row.gate_report["advisories"]), (
            "and the reader is told so")

    def test_a_sentence_and_the_figure_inside_it_are_not_two_answers(
            self, db, rhp_doc):
        """One line of the prospectus states both share counts.

        "57,282,100 Equity Shares bearing face value of Rs 2 each" holds two
        figures, so the narrowing step rightly refuses to guess between them
        and hands the sentence back whole. The second reader's bare figure
        was narrowed before the comparison and the first reader's sentence was
        not, so the two sides were prepared differently and the difference was
        reported as the readers contradicting each other. Both were right.
        Post-issue share capital was refused this way in the December
        measurement.
        """
        sentence = Extraction(
            found=True, value="57,282,100 Equity Shares bearing face value of Rs 2 each",
            unit="SHARES", period="", page=84,
            quote="57,282,100 Equity Shares bearing face value", confidence=0.9)
        bare = sentence.model_copy(update={"value": "57,282,100"})
        llm = SecondReader(sentence, bare)
        report = ExtractionPipeline(db, RUN, llm=llm).run(
            rhp_doc, only=["post_issue_shares"])

        row = db.query(ExtractedField).filter_by(
            field_key="post_issue_shares").order_by(
            ExtractedField.id.desc()).first()
        assert row is not None
        assert "disagree" not in (row.missing_reason or ""), (
            f"held as a contradiction: {row.missing_reason}")
        assert report.failed == 0


class TestRouting:
    def test_the_prompt_carries_only_a_few_pages(self, db, rhp_doc):
        _, llm = run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT},
                          only=["pat_fy26"])
        assert llm.prompts[0].count("===== PAGE ") <= 6

    def test_pages_are_headed_by_their_printed_number(self, db, rhp_doc):
        _, llm = run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT},
                          only=["pat_fy26"])
        assert "===== PAGE 329 =====" in llm.prompts[0]


class TestReport:
    def test_the_summary_counts_every_outcome(self, db, rhp_doc):
        report, _ = run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT},
                             only=["pat_fy26", "pat_fy25", "lead_managers"])
        s = report.summary()
        assert s["fields"] == 3 and s["verified"] == 1
        assert s["missing"] == 2 and s["run_id"] == RUN


def test_the_page_cache_does_not_leak_between_documents(db):
    """Page 3 of one document is not page 3 of another.

    The router caches each page's normalised text for keyword scoring,
    keyed by page number. Carried from one document to the next, it would
    score a field against text from a different file. The bug is invisible
    while only one document is long enough to need scoring, which is why
    this test pins the behaviour rather than the symptom.
    """
    from backend.models.core import Confidentiality, Document, DocumentType
    from backend.services.extractor.annotations import AnnotationSource
    from backend.services.extractor.pipeline import ExtractionPipeline

    rhp = Document(doc_id="RHP-001", file_name="Tonbo imaging India limited RHP.pdf",
                   stored_path=RHP, doc_type=DocumentType.RHP,
                   confidentiality=Confidentiality.PUBLIC,
                   checksum_sha256="a" * 64, page_count=554)
    db.add(rhp)
    db.flush()

    pipeline = ExtractionPipeline(db, "run-cache", llm=AnnotationSource())
    pipeline.run(rhp, only=["pat_fy26"])
    assert pipeline._page_cache, "the RHP is long enough to be scored"

    ad = Document(
        doc_id="PRICE_BAND_AD-001",
        file_name="TIIL_Price Band Ad_FE_12.10.2026.pdf",
        stored_path="data/sources/02_Public_Input_Data/"
                    "TIIL_Price Band Ad_FE_12.10.2026.pdf",
        doc_type=DocumentType.PRICE_BAND_AD,
        confidentiality=Confidentiality.PUBLIC,
        checksum_sha256="b" * 64, page_count=6)
    db.add(ad)
    db.flush()

    pipeline.run(ad, only=["price_band_lower"])
    leaked = [p for p in pipeline._page_cache if p > ad.page_count]
    assert leaked == [], (
        f"pages {leaked} are cached from the previous document and could be "
        f"scored as pages of this one")


class TestAReadingIsSavedAsSoonAsItIsMade:
    """A pass commits each field, not the whole catalogue at the end.

    Reading one field takes tens of seconds against a real model, so a
    catalogue takes tens of minutes. When the pass held a single write
    transaction for all of it, three things followed: nothing was visible
    until the end, so the screen could not tell work from a hang; a failure
    part way discarded every reading already paid for; and because SQLite
    permits one writer at a time, unrelated requests queued behind the pass
    and then failed, which is how an extraction died with "database is
    locked" while recording a sign-in.
    """

    def _commits(self, db, monkeypatch):
        """How many readings existed at each commit during the pass."""
        seen: list[int] = []
        real = db.commit

        def spy():
            real()
            seen.append(db.query(ExtractedField).count())

        monkeypatch.setattr(db, "commit", spy)
        return seen

    def test_each_field_is_committed_as_it_is_read(self, db, rhp_doc, monkeypatch):
        seen = self._commits(db, monkeypatch)
        run_with(db, rhp_doc,
                 {"Profit after tax, FY2026": TRUE_PAT},
                 only=["pat_fy26", "revenue_fy25", "registrar"])

        assert len(seen) >= 3, (
            f"three fields were read and the pass committed {len(seen)} "
            f"time(s). Each reading should be committed as it is made.")
        assert seen == sorted(seen), (
            f"the number of stored readings fell during the pass: {seen}")
        assert seen[0] < seen[-1], (
            f"every reading appeared at the same commit ({seen}), so the "
            f"pass is still saving all of its work at the end.")

    def test_a_reading_is_whole_when_it_is_committed(self, db, rhp_doc, monkeypatch):
        """A field, its page and its audit entry land together."""
        from backend.models import AuditEvent

        pairs: list[tuple[int, int]] = []
        real = db.commit

        def spy():
            real()
            pairs.append((db.query(ExtractedField).count(),
                          db.query(AuditEvent).filter(
                              AuditEvent.action.in_((
                                  "field.verified", "field.rejected",
                                  "field.not_found"))).count()))

        monkeypatch.setattr(db, "commit", spy)
        run_with(db, rhp_doc, {"Profit after tax, FY2026": TRUE_PAT},
                 only=["pat_fy26", "revenue_fy25"])

        for fields, events in pairs:
            assert fields == events, (
                f"at one commit there were {fields} reading(s) but {events} "
                f"audit entr(ies). A reading and its trail must be written "
                f"in the same transaction, or a crash can separate them.")
