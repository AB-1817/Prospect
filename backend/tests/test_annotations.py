"""The hand-annotated gold set, and the scoring built on it.

The gold set is the only place in this system where a human asserts a figure
rather than the pipeline deriving one, so it is the place where an unchecked
claim would do the most damage: every accuracy number we report is measured
against it. These tests exist so that the benchmark is itself under test.

The central one is `TestEveryAssertionSurvivesTheGate`. It pushes all 37
asserted annotations through the same verifier a model's answer faces,
against the real PDFs. If an annotator mistyped a page, truncated a quote so
that the figure fell outside it, or declared the wrong unit, that test fails
and names the entry. It has already caught seven such mistakes.

The second group is about what the gold set is allowed to say. An absence
has to carry a reason, an assertion has to carry a page and a quote, and an
annotation belongs to one named document -- not to a kind of document, since
the package holds two exchange filings and only one of them carries any
given sentence.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend.models.core import ExtractedField, VerificationStatus
from backend.services.extractor.annotations import (
    ABSENT_BOTH,
    AGREE,
    ANNOTATOR,
    DISAGREE,
    INVENTED,
    MISSED,
    UNANNOTATED,
    AnnotationSource,
    load_gold_set,
    score,
)
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.router import route_field
from backend.services.extractor.verifier import verify
from backend.services.parser.pdf_parser import (
    build_page_labels,
    invert_labels,
    load,
)
from backend.services.parser.section_map import build_section_map

SOURCES = "data/sources/02_Public_Input_Data"
RESULTS = ("data/sources/05_Post_Offer_Public_Disclosures/"
           "TONBO_Outcome_BM_05112026_NSE.pdf")

#: The file each source tier is annotated from, for entries that name no
#: document of their own. An entry that does name one is resolved against
#: that file instead -- a witness is a reading of one particular document,
#: and checking it against its tier's default would check the wrong page.
DOCS = {
    "rhp": f"{SOURCES}/Tonbo imaging India limited RHP.pdf",
    "exchange": f"{SOURCES}/Issue Information - NSE India.pdf",
    "anchor": f"{SOURCES}/Anchor Intimation Letter.pdf",
    "rating": f"{SOURCES}/Rating Rationale.pdf",
    "results": RESULTS,
}

#: Every source file, by name, so an entry's `document` resolves directly.
BY_NAME = {
    "TONBO_Outcome_BM_05112026_NSE.pdf": RESULTS,
    "Tonbo imaging India limited RHP.pdf": f"{SOURCES}/Tonbo imaging India limited RHP.pdf",
    "Issue Information - NSE India.pdf": f"{SOURCES}/Issue Information - NSE India.pdf",
    "Anchor Intimation Letter.pdf": f"{SOURCES}/Anchor Intimation Letter.pdf",
    "Rating Rationale.pdf": f"{SOURCES}/Rating Rationale.pdf",
    "TIIL_Price Band Ad_FE_12.10.2026.pdf": f"{SOURCES}/TIIL_Price Band Ad_FE_12.10.2026.pdf",
    "TIIL_Price Band Ad_Jansatta_12.10.2026.pdf": f"{SOURCES}/TIIL_Price Band Ad_Jansatta_12.10.2026.pdf",
}

RUN = "run-gold-test"


@pytest.fixture(scope="module")
def gold():
    return load_gold_set()


@pytest.fixture(scope="module")
def catalogue():
    return load_catalogue()


@pytest.fixture(scope="module")
def gate(catalogue):
    """Run one gold entry through the real verifier against the real file.

    Module-scoped and memoised because loading the 554-page RHP is the
    expensive part; every entry of a given source reuses one parse.
    """
    loaded: dict[str, tuple] = {}
    route_cache: dict = {}

    def run(entry):
        spec = catalogue.by_key(entry.key)
        assert spec is not None, f"{entry.key} is annotated but not in the catalogue"
        path = BY_NAME.get(entry.document) or DOCS[spec.source]
        if path not in loaded:
            doc = load(path)
            loaded[path] = (doc, build_section_map(doc),
                            build_page_labels(doc))
        doc, sections, labels = loaded[path]
        pages = route_field(doc, spec, sections, route_cache).pages
        return verify(spec, entry.as_extraction(), doc, pages, labels,
                      invert_labels(labels)), pages

    return run


def _asserted_ids(gold) -> list[str]:
    return [e.key for e in gold.asserted]


class TestTheGoldSetIsWellFormed:
    def test_it_is_not_empty(self, gold):
        assert len(gold) >= 40

    def test_every_key_is_in_the_field_catalogue(self, gold, catalogue):
        unknown = [e.key for e in gold if catalogue.by_key(e.key) is None]
        assert unknown == []

    def test_no_key_is_annotated_twice(self, gold):
        keys = [e.key for e in gold]
        assert len(keys) == len(set(keys))

    def test_every_assertion_carries_a_page_a_value_and_a_quote(self, gold):
        thin = [e.key for e in gold.asserted
                if not (e.page and e.value and e.quote)]
        assert thin == []

    def test_every_assertion_names_the_document_it_was_read_from(self, gold):
        """A reading belongs to one file, not to a kind of file.

        Two exchange filings sit in the package. An annotation that named
        only the tier would be offered to both, and the one that does not
        carry the sentence would report a gate failure that is really a
        bookkeeping error.
        """
        unsourced = [e.key for e in gold.asserted if not e.document]
        assert unsourced == []

    def test_every_recorded_absence_says_why(self, gold):
        """An absence is a claim about the document and needs its reason."""
        silent = [e.key for e in gold.absent if not e.note.strip()]
        assert silent == []

    def test_an_absence_asserts_no_figure(self, gold):
        assert [e.key for e in gold.absent if e.value] == []

    def test_it_has_a_digest_and_a_version(self, gold):
        assert gold.version and gold.digest

    def test_the_digest_matches_the_entries(self, gold):
        """A changed annotation must change the stamp that scoring reports.

        Every scorecard carries the digest. If the file could be edited
        without the digest moving, two runs reported against "the same gold
        set" could have been measured against different numbers.
        """
        again = load_gold_set.__wrapped__()
        assert again.digest == gold.digest


class TestEveryAssertionSurvivesTheGate:
    """The annotations get no privilege for being human.

    Each is pushed through the verifier against the real PDF: the sentence
    must be on the cited page, the figure must be inside the sentence, the
    unit must agree. A failure here is a finding about the annotation.
    """

    def test_the_whole_asserted_set_passes(self, gold, gate):
        failures = []
        for entry in gold.asserted:
            result, pages = gate(entry)
            if not result.passed:
                failures.append(f"{entry.key} (p{entry.page}): "
                                f"{result.failed_check}: {result.reason} "
                                f"| routed {pages}")
        assert failures == [], "\n".join(failures)

    def test_the_gate_recovers_a_box_for_every_assertion(self, gold, gate):
        """Click-to-source is only real if the quote has coordinates."""
        boxless = [e.key for e in gold.asserted if gate(e)[0].bbox is None]
        assert boxless == []

    def test_routing_reaches_the_annotated_page_for_every_assertion(
            self, gold, gate, catalogue):
        """The router is what decides which pages a model would ever see.

        If routing missed the page a human found the figure on, the model
        could not have found it either, however good the model is. That is
        a defect in the section map or the field's hints, not in extraction.
        """
        missed = []
        for entry in gold.asserted:
            result, pages = gate(entry)
            if result.pdf_page is not None and result.pdf_page not in pages:
                missed.append(f"{entry.key}: page {result.pdf_page} "
                              f"not in routed {pages}")
        assert missed == []


class TestAMovedCommaIsCaught:
    """A deliberately corrupted annotation must be rejected.

    If the suite above passed only because the gate waves annotations
    through, these would pass too. They must not.
    """

    def test_a_figure_not_in_the_quote_is_rejected(self, gold, gate):
        entry = gold.get("offer_for_sale_shares")
        tampered = type(entry)(**{**entry.__dict__, "value": "12174047"})
        assert not gate(tampered)[0].passed

    def test_a_page_the_sentence_is_not_on_is_rejected(self, gold, gate):
        entry = gold.get("offer_for_sale_shares")
        moved = type(entry)(**{**entry.__dict__, "page": entry.page + 40})
        assert not gate(moved)[0].passed

    def test_a_quote_the_page_does_not_carry_is_rejected(self, gold, gate):
        entry = gold.get("offer_for_sale_shares")
        invented = type(entry)(**{
            **entry.__dict__,
            "quote": "The Offer comprises 12,174,046 Equity Shares "
                     "reserved for the chairman's cousin",
        })
        assert not gate(invented)[0].passed


class TestTheAnnotationSource:
    def test_it_answers_for_an_annotated_field(self, gold):
        source = AnnotationSource(gold)
        entry = gold.asserted[0]
        reply = source.for_field(entry.key, entry.document)
        assert reply.found and reply.value == entry.value

    def test_it_stamps_no_confidence(self, gold):
        """Confidence is a model's self-report. A reading has none.

        Nothing downstream may treat an annotation as more certain than a
        model's answer, because nothing downstream is allowed to treat
        confidence as authority in the first place.
        """
        source = AnnotationSource(gold)
        entry = gold.asserted[0]
        assert source.for_field(entry.key, entry.document).confidence == 0.0

    def test_it_does_not_offer_a_reading_to_another_document(self, gold):
        source = AnnotationSource(gold)
        entry = gold.asserted[0]
        reply = source.for_field(entry.key, "Some Other Filing.pdf")
        assert not reply.found

    def test_an_absence_comes_back_as_not_found(self, gold):
        source = AnnotationSource(gold)
        entry = gold.absent[0]
        assert not source.for_field(entry.key, entry.document).found

    def test_an_unannotated_field_comes_back_as_not_found(self, gold):
        assert not AnnotationSource(gold).for_field("no_such_field").found

    def test_it_declines_to_be_asked_twice(self):
        """A fixed source read twice returns the same answer.

        The second pass exists to catch a model disagreeing with itself.
        Running it against a file would manufacture agreement out of one
        reading, so the source declares that it cannot be asked again and
        the pipeline skips the pass rather than recording a false check.
        """
        assert AnnotationSource().supports_second_pass is False

    def test_the_prompt_is_accepted_and_ignored(self, gold):
        source = AnnotationSource(gold)
        entry = gold.asserted[0]
        reply = source.extract("say whatever you like", key=entry.key,
                               document=entry.document)
        assert reply.extraction.value == entry.value

    def test_it_names_itself_rather_than_a_model(self, gold):
        assert AnnotationSource(gold).model == ANNOTATOR


def _reading(key: str, canonical: Decimal | str, unit: str | None = None,
             status: VerificationStatus = VerificationStatus.VERIFIED,
             ) -> ExtractedField:
    """A verified reading, as the pipeline would have written it.

    canonical_text is the authority the scorer reads, which is why the
    tests set it explicitly rather than leaning on the float beside it.
    """
    text = str(canonical)
    return ExtractedField(
        run_id=RUN, field_key=key, label=key, raw_value=text,
        canonical_text=text, canonical_unit=unit, page=1, quote="quoted",
        status=status, model_name=ANNOTATOR, model_confidence=0.0)


def _expected(entry) -> Decimal:
    """The annotation's figure on the canonical scale the engines use."""
    from backend.services.engine.units import UnitMismatch, normalise
    try:
        return normalise(entry.numeric(), entry.unit).value
    except UnitMismatch:
        return entry.numeric()


@pytest.fixture
def numeric_entry(gold):
    return next(e for e in gold.asserted if e.numeric() is not None)


class TestScoring:
    def test_an_empty_run_scores_every_assertion_as_missed(self, db, gold):
        card = score(db, RUN)
        assert card.of(AGREE) == []
        assert len(card.of(MISSED)) == len(gold.asserted)

    def test_an_empty_run_still_credits_the_recorded_absences(self, db, gold):
        """Not finding what is not there is a correct answer.

        If absences were ignored, a system that found nothing at all would
        score zero rather than being credited for the eleven fields the
        documents genuinely do not state.
        """
        card = score(db, RUN)
        assert len(card.of(ABSENT_BOTH)) == len(gold.absent)

    def test_a_matching_reading_agrees(self, db, numeric_entry):
        entry = numeric_entry
        db.add(_reading(entry.key, _expected(entry)))
        db.flush()
        assert entry.key in [c.key for c in score(db, RUN).of(AGREE)]

    def test_a_different_figure_disagrees(self, db, numeric_entry):
        entry = numeric_entry
        db.add(_reading(entry.key, _expected(entry) + Decimal(1)))
        db.flush()
        assert entry.key in [c.key for c in score(db, RUN).of(DISAGREE)]

    def test_a_figure_for_a_field_the_document_does_not_state_is_invented(
            self, db, gold):
        entry = gold.absent[0]
        db.add(_reading(entry.key, "1"))
        db.flush()
        assert entry.key in [c.key for c in score(db, RUN).of(INVENTED)]

    def test_a_field_outside_the_gold_set_is_not_judged(self, db, gold):
        db.add(_reading("issue_size_lower", "809.57", "INR_CRORE"))
        db.flush()
        card = score(db, RUN)
        assert "issue_size_lower" in [c.key for c in card.of(UNANNOTATED)]

    def test_an_unjudged_field_does_not_move_the_accuracy(self, db, gold):
        before = score(db, RUN).accuracy
        db.add(_reading("issue_size_lower", "809.57", "INR_CRORE"))
        db.flush()
        assert score(db, RUN).accuracy == before

    def test_a_blocked_reading_is_not_counted_as_an_answer(
            self, db, numeric_entry):
        """Only what cleared the gate may be scored.

        A value the gate rejected never reaches an output, so counting it
        as a correct extraction would measure the model rather than the
        system -- and the system's claim is about what it releases.
        """
        entry = numeric_entry
        db.add(_reading(entry.key, _expected(entry),
                        status=VerificationStatus.FAILED))
        db.flush()
        assert entry.key in [c.key for c in score(db, RUN).of(MISSED)]

    def test_the_scorecard_stamps_the_gold_digest(self, db, gold):
        assert score(db, RUN).summary()["gold_digest"] == gold.digest

    def test_every_annotation_is_judged(self, db, gold):
        card = score(db, RUN)
        assert card.judged == len(gold)


class TestWitnesses:
    """A second reading of one field, from a document that also states it.

    The price band is printed by the exchange filing and again by both price
    band advertisements. A witness lets the annotations answer for those
    documents too, so corroboration can be shown with the model switched
    off -- and it is deliberately kept out of the score, because accuracy is
    agreement per field and counting the price band three times would pad
    the denominator with the easiest readings in the package.
    """

    def test_the_gold_set_carries_witnesses(self, gold):
        assert gold.witnesses

    def test_a_witness_is_not_counted_as_a_scored_field(self, gold):
        assert len(gold) == len({e.key for e in gold})

    def test_a_witness_answers_for_its_own_document(self, gold):
        source = AnnotationSource(gold)
        witness = gold.witnesses[0]
        reply = source.for_field(witness.key, witness.document)
        assert reply.found and reply.value == witness.value

    def test_the_authoritative_source_still_answers_for_itself(self, gold):
        witness = gold.witnesses[0]
        primary = gold.get(witness.key)
        reply = AnnotationSource(gold).for_field(primary.key, primary.document)
        assert reply.found and reply.value == primary.value

    def test_a_witness_is_not_offered_for_some_third_document(self, gold):
        witness = gold.witnesses[0]
        reply = AnnotationSource(gold).for_field(witness.key, "Elsewhere.pdf")
        assert not reply.found

    def test_the_refusal_names_every_document_the_field_was_read_from(self,
                                                                      gold):
        witness = gold.witnesses[0]
        reply = AnnotationSource(gold).for_field(witness.key, "Elsewhere.pdf")
        assert witness.document in reply.not_found_reason

    def test_a_witness_states_the_same_figure_as_its_primary(self, gold):
        """A witness that disagreed would be a conflict, not an annotation.

        A real disagreement between two documents belongs in the run, found
        by the conflict scanner. Recording one inside the gold set would
        hide it: the benchmark would be asserting both values are correct.
        """
        for witness in gold.witnesses:
            primary = gold.get(witness.key)
            assert witness.numeric() == primary.numeric(), witness.key

    def test_every_witness_survives_the_gate(self, gold, gate, reads_scans):
        """Including the two that were read by OCR off a newspaper scan.

        Those two need an OCR engine or the cache of one's output, so this
        skips where neither exists rather than reporting the gate's correct
        refusal of an unreadable page as a failure.
        """
        failures = []
        for witness in gold.witnesses:
            result, pages = gate(witness)
            if not result.passed:
                failures.append(f"{witness.key} from {witness.document} "
                                f"(p{witness.page}): {result.failed_check}: "
                                f"{result.reason} | routed {pages}")
        assert failures == [], "\n".join(failures)


class TestTheGoldSetRefusesAMalformedWitness:
    """The validation exists because each of these would be a quiet lie."""

    def _write(self, tmp_path, entries: str):
        path = tmp_path / "gold.yaml"
        path.write_text("version: '1.0.0'\nannotated_on: '2026-12-19'\n"
                        "entries:\n" + entries, encoding="utf-8")
        return path

    def test_a_field_annotated_twice_without_the_flag_is_refused(self,
                                                                 tmp_path):
        path = self._write(tmp_path, """
  - key: price_band_lower
    document: "A.pdf"
    page: 1
    value: "665"
    quote: "price band 665"
  - key: price_band_lower
    document: "B.pdf"
    page: 1
    value: "665"
    quote: "price band 665"
""")
        with pytest.raises(ValueError, match="twice"):
            load_gold_set.__wrapped__(path)

    def test_a_witness_with_no_field_to_corroborate_is_refused(self, tmp_path):
        path = self._write(tmp_path, """
  - key: price_band_lower
    corroborates: true
    document: "A.pdf"
    page: 1
    value: "665"
    quote: "price band 665"
""")
        with pytest.raises(ValueError, match="not annotated from its own"):
            load_gold_set.__wrapped__(path)

    def test_a_witness_that_names_no_document_is_refused(self, tmp_path):
        path = self._write(tmp_path, """
  - key: price_band_lower
    document: "A.pdf"
    page: 1
    value: "665"
    quote: "price band 665"
  - key: price_band_lower
    corroborates: true
    page: 1
    value: "665"
    quote: "price band 665"
""")
        with pytest.raises(ValueError, match="does not name the document"):
            load_gold_set.__wrapped__(path)

    def test_one_document_read_twice_is_not_two_sources(self, tmp_path):
        path = self._write(tmp_path, """
  - key: price_band_lower
    document: "A.pdf"
    page: 1
    value: "665"
    quote: "price band 665"
  - key: price_band_lower
    corroborates: true
    document: "A.pdf"
    page: 2
    value: "665"
    quote: "price band 665"
""")
        with pytest.raises(ValueError, match="not two sources agreeing"):
            load_gold_set.__wrapped__(path)

    def test_a_witness_that_states_nothing_is_refused(self, tmp_path):
        path = self._write(tmp_path, """
  - key: price_band_lower
    document: "A.pdf"
    page: 1
    value: "665"
    quote: "price band 665"
  - key: price_band_lower
    corroborates: true
    absent: true
    document: "B.pdf"
    note: "not stated here"
""")
        with pytest.raises(ValueError, match="not a witness"):
            load_gold_set.__wrapped__(path)


class TestPeriodGuidanceNamesTheColumn:
    """A period as the catalogue names it is not a period as a page prints it.

    Every period mismatch measured on the Tonbo prospectus had one shape: the
    reader took the interim column, which sits leftmost in an Indian restated
    table and carries the same year number as the full year asked for. These
    tests pin the sentences that tell a reader which heading to look for.
    """

    def test_a_financial_year_is_translated_to_its_closing_date(self):
        from backend.services.extractor.contract import period_guidance
        said = " ".join(period_guidance("FY2026"))
        assert "twelve months" in said
        assert "April 1, 2025" in said and "March 31, 2026" in said

    def test_the_interim_column_is_named_as_the_wrong_answer(self):
        from backend.services.extractor.contract import period_guidance
        said = " ".join(period_guidance("FY2026"))
        # The trap: June 30 2026 falls inside FY2027, not FY2026.
        assert "June 30, 2026" in said
        assert "not FY2026" in said

    def test_the_preceding_year_is_named_too(self):
        from backend.services.extractor.contract import period_guidance
        said = " ".join(period_guidance("FY2026"))
        assert "March 31, 2025" in said and "FY2025" in said

    def test_a_first_quarter_resolves_to_the_prior_calendar_year(self):
        from backend.services.extractor.contract import period_guidance
        said = " ".join(period_guidance("Q1FY2027"))
        # Q1 of FY2027 is April to June 2026, not 2027.
        assert "June 30, 2026" in said
        assert "2027" not in said.replace("Q1FY2027", "")

    def test_a_quarter_warns_against_the_adjacent_full_year(self):
        from backend.services.extractor.contract import period_guidance
        assert "FY2026" in " ".join(period_guidance("Q1FY2027"))

    def test_an_unrecognised_period_still_gets_a_sentence(self):
        from backend.services.extractor.contract import period_guidance
        said = period_guidance("calendar 2026")
        assert said and "calendar 2026" in said[0]

    def test_no_period_means_no_guidance_in_the_prompt(self):
        from backend.services.extractor.contract import build_prompt

        class Spec:
            label, hint, unit, period = "Registrar", "", None, None

        assert "Before you answer" not in build_prompt(Spec(), "PAGE 1\ntext")

    def test_the_prompt_repeats_the_period_below_the_pages(self):
        from backend.services.extractor.contract import build_prompt

        class Spec:
            label, hint, unit, period = "PAT", "", "INR_MILLION", "FY2026"

        prompt = build_prompt(Spec(), "PAGE 89\nsome table")
        head, _, tail = prompt.partition("PAGE 89")
        # Stated once above the pages and once below them: the column is
        # chosen after a long document has been read, not before.
        assert "March 31, 2026" in head and "March 31, 2026" in tail
        assert "wrong one" in tail

    def test_the_catalogue_does_not_leak_an_answer_into_a_hint(self):
        """A hint that contains the expected value would be copied, not read."""
        from backend.services.extractor.annotations import load_gold_set
        from backend.services.extractor.field_catalogue import load_catalogue

        hints = {s.key: (s.hint or "") for s in load_catalogue()}
        for entry in load_gold_set().asserted:
            value = (entry.value or "").strip()
            if len(value) < 4:
                continue
            assert value not in hints.get(entry.key, ""), (
                f"the hint for {entry.key} contains its own answer {value!r}; "
                f"the reader could satisfy the gate without reading the page")
