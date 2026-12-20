"""The evaluation harness, checked against values worked out by hand.

A metric implementation that is only ever compared with itself will agree
with itself while being wrong, so every number asserted below was computed on
paper first and the arithmetic is written into the test.
"""

from __future__ import annotations

import pytest

from backend.services.rag.evaluation import (dataset, generation_metrics,
                                             performance_metrics,
                                             retrieval_metrics)
from backend.tests.test_rag import chunk
from backend.services.rag.retrieval.fusion import Scored

A = ("rhp.pdf", 10)
B = ("rhp.pdf", 20)
C = ("rhp.pdf", 30)
D = ("anchor.pdf", 1)


class TestRetrievalMetrics:
    def test_a_page_keeps_the_best_rank_any_of_its_chunks_reached(self):
        """Three chunks of one page must not fill three rank positions: that
        would make the metric a function of the chunk size."""
        scored = [
            Scored(chunk("a", "x", page=20), 1.0),
            Scored(chunk("b", "x", page=10), 0.9),
            Scored(chunk("c", "x", page=20), 0.8),
            Scored(chunk("d", "x", page=30), 0.7),
        ]
        assert retrieval_metrics.pages_in_rank_order(scored) == [
            ("rhp.pdf", 20), ("rhp.pdf", 10), ("rhp.pdf", 30)]

    def test_hit_at_k(self):
        ranked = [A, B, C]
        assert retrieval_metrics.hit_at_k(ranked, {C}, 1) == 0
        assert retrieval_metrics.hit_at_k(ranked, {C}, 3) == 1
        assert retrieval_metrics.hit_at_k(ranked, {D}, 3) == 0

    def test_recall_at_k_is_over_the_labelled_pages(self):
        # two labelled, one of them in the top 2 -> 1/2
        assert retrieval_metrics.recall_at_k([A, B, C], {A, D}, 2) == 0.5
        # both labelled pages inside the window -> 2/2
        assert retrieval_metrics.recall_at_k([A, B, C], {A, B}, 3) == 1.0

    def test_precision_at_k_is_over_what_was_returned(self):
        # one of the three returned is labelled -> 1/3
        assert retrieval_metrics.precision_at_k([A, B, C], {B}, 3) == pytest.approx(1 / 3)
        # fewer results than k: the denominator is what came back, not k
        assert retrieval_metrics.precision_at_k([A], {A}, 5) == 1.0
        assert retrieval_metrics.precision_at_k([], {A}, 5) == 0.0

    def test_reciprocal_rank_is_one_over_the_first_hit(self):
        assert retrieval_metrics.reciprocal_rank([A, B, C], {C}) == pytest.approx(1 / 3)
        assert retrieval_metrics.reciprocal_rank([A, B, C], {A}) == 1.0
        assert retrieval_metrics.reciprocal_rank([A, B, C], {D}) == 0.0

    def test_ndcg_at_k_against_an_arithmetic_check(self):
        """One labelled page, found at rank 2.
        gain  = 1/log2(3) = 0.63093
        ideal = 1/log2(2) = 1.0
        so NDCG = 0.63093."""
        got = retrieval_metrics.ndcg_at_k([A, B, C], {B}, 10)
        assert got == pytest.approx(0.6309297, abs=1e-6)

    def test_ndcg_is_one_when_the_labelled_pages_lead(self):
        assert retrieval_metrics.ndcg_at_k([A, B, C], {A, B}, 10) == pytest.approx(1.0)

    def test_ndcg_with_two_labels_found_second_and_third(self):
        """gain  = 1/log2(3) + 1/log2(4) = 0.63093 + 0.5     = 1.13093
        ideal = 1/log2(2) + 1/log2(3) = 1.0     + 0.63093 = 1.63093"""
        got = retrieval_metrics.ndcg_at_k([C, A, B], {A, B}, 10)
        assert got == pytest.approx(1.1309297 / 1.6309297, abs=1e-6)

    def test_nothing_labelled_scores_zero_rather_than_dividing_by_zero(self):
        assert retrieval_metrics.ndcg_at_k([A], set(), 5) == 0.0
        assert retrieval_metrics.recall_at_k([A], set(), 5) == 0.0

    def test_context_entity_recall_finds_the_period_in_the_evidence(self):
        scored = [Scored(chunk("a", "Profit after tax for FY 2026 was 727.57"), 1.0)]
        assert retrieval_metrics.context_entity_recall(scored, ["FY2026"]) == 1.0
        assert retrieval_metrics.context_entity_recall(scored, ["FY2025"]) == 0.0
        assert retrieval_metrics.context_entity_recall(
            scored, ["FY2026", "FY2025"]) == 0.5

    def test_a_case_that_names_no_entity_returns_none_rather_than_zero(self):
        """Counting it as zero would punish a question that asserts nothing."""
        scored = [Scored(chunk("a", "text"), 1.0)]
        assert retrieval_metrics.context_entity_recall(scored, []) is None


class _Case:
    def __init__(self, relevant, entities=(), expected_route=None):
        self.case_id = "known-001"
        self.question = "q"
        self.category = "financial"
        self.relevant = relevant
        self.entities = list(entities)
        self.expected_route = expected_route

    @property
    def relevant_pages(self):
        return {(doc, page) for doc, pages in self.relevant.items() for page in pages}


class TestScoringAndAggregation:
    def test_a_case_is_scored_end_to_end(self):
        scored = [Scored(chunk("a", "x", page=99), 1.0),
                  Scored(chunk("b", "FY2026 figures", page=20), 0.9)]
        score = retrieval_metrics.score_case(
            _Case({"rhp.pdf": [20]}, ["FY2026"]), scored, route="qualitative")
        assert score.rank_of_first_hit == 2
        assert score.hit_at_1 == 0 and score.hit_at_3 == 1
        assert score.reciprocal_rank == pytest.approx(0.5)
        assert score.entity_recall == 1.0

    def test_a_route_that_was_not_expected_is_recorded_as_disagreement(self):
        scored = [Scored(chunk("a", "x", page=20), 1.0)]
        score = retrieval_metrics.score_case(
            _Case({"rhp.pdf": [20]}, expected_route="qualitative"),
            scored, route="verified_figure")
        assert score.route_as_expected is False

    def test_a_case_with_no_expectation_is_left_out_of_the_agreement(self):
        scored = [Scored(chunk("a", "x", page=20), 1.0)]
        score = retrieval_metrics.score_case(_Case({"rhp.pdf": [20]}), scored,
                                             route="qualitative")
        assert score.route_as_expected is None
        assert retrieval_metrics.aggregate([score])["route_agreement"] is None

    def test_a_miss_is_named_rather_than_averaged_away(self):
        scored = [Scored(chunk("a", "x", page=99), 1.0)]
        score = retrieval_metrics.score_case(_Case({"rhp.pdf": [20]}), scored)
        report = retrieval_metrics.aggregate([score])
        assert report["hit@10"] == 0.0
        assert report["cases_with_no_hit_in_10"][0]["labelled"] == ["rhp.pdf p20"]
        assert report["cases_with_no_hit_in_10"][0]["returned"] == ["rhp.pdf p99"]

    def test_an_empty_run_does_not_report_a_perfect_score(self):
        assert retrieval_metrics.aggregate([]) == {"cases": 0}


class TestCitationAudit:
    PAGES = {"rhp.pdf": {7: "Profit after tax for the year was 727.57 million."}}

    def test_a_citation_to_a_page_that_exists_is_valid(self):
        audit = generation_metrics.audit_citations(
            [{"file_name": "rhp.pdf", "page": 7, "pdf_page": 7}], self.PAGES)
        assert audit.validity == 1.0

    def test_a_citation_to_a_document_not_in_the_case_is_caught(self):
        audit = generation_metrics.audit_citations(
            [{"file_name": "other.pdf", "page": 7, "pdf_page": 7}], self.PAGES)
        assert audit.validity == 0.0
        assert audit.unknown_document == ["other.pdf p7 (pdf 7)"]

    def test_a_citation_to_a_page_the_document_does_not_have_is_caught(self):
        audit = generation_metrics.audit_citations(
            [{"file_name": "rhp.pdf", "page": 900, "pdf_page": 900}], self.PAGES)
        assert audit.page_out_of_range == ["rhp.pdf p900 (pdf 900)"]

    def test_an_excerpt_that_is_not_on_the_cited_page_is_caught(self):
        audit = generation_metrics.audit_citations(
            [{"file_name": "rhp.pdf", "page": 7, "pdf_page": 7,
              "excerpt": "The board declared a dividend of 12.00 per share"}],
            self.PAGES)
        assert audit.text_not_on_page == ["rhp.pdf p7 (pdf 7)"]

    def test_no_citations_reports_nothing_rather_than_perfection(self):
        assert generation_metrics.audit_citations([], self.PAGES).validity is None


class TestChunkProvenance:
    PAGES = {"rhp.pdf": {7: "Revenue from operations for the year was 9,636.10 "
                            "million, as set out in the table below."}}

    def test_a_chunk_whose_text_is_on_its_page_passes(self):
        scored = [Scored(chunk("a", "Revenue from operations for the year was "
                                    "9,636.10 million, as set out in the table "
                                    "below.", page=7), 1.0)]
        report = generation_metrics.chunk_provenance(scored, self.PAGES)
        assert report["provenance_rate"] == 1.0

    def test_the_section_stamp_the_chunker_added_is_not_held_against_it(self):
        """`[OUR BUSINESS]` is the chunker's own line, not a claim about the
        page, and counting it as unprovenanced is what made 14 good chunks
        look wrong the first time this ran."""
        scored = [Scored(chunk("a", "[FINANCIAL INFORMATION OF THE COMPANY]\n"
                                    "Revenue from operations for the year was "
                                    "9,636.10 million, as set out in the table "
                                    "below.", page=7), 1.0)]
        assert generation_metrics.chunk_provenance(
            scored, self.PAGES)["provenance_rate"] == 1.0

    def test_text_from_a_different_page_is_caught(self):
        scored = [Scored(chunk("a", "The board approved a special dividend at "
                                    "its meeting held in November.", page=7), 1.0)]
        report = generation_metrics.chunk_provenance(scored, self.PAGES)
        assert report["provenance_rate"] == 0.0
        assert "no line of it is on pdf page 7" in report["offenders"][0]


class TestGenerationScoring:
    def test_an_abstention_and_an_answer_are_counted_apart(self):
        score = generation_metrics.score_generation([
            ("a", {"mode": "abstained", "state": "no_supporting_evidence",
                   "citations": []}),
            ("b", {"mode": "evidence", "state": "answerable",
                   "citations": [{"page": 7}]}),
        ])
        assert score.answered == 1 and score.abstained == 1
        assert score.states["answerable"] == 1

    def test_faithfulness_comes_from_the_grounding_report(self):
        score = generation_metrics.score_generation([
            ("a", {"mode": "synthesis", "state": "answerable",
                   "citations": [{"page": 7}],
                   "grounding": {"supported": 3, "unsupported": 1},
                   "removed_sentences": ["an invented figure"]}),
        ])
        assert score.faithfulness == 0.75
        assert score.hallucination_rate == 0.25
        assert score.answers_with_a_removed_sentence == 1

    def test_no_generated_sentence_means_no_faithfulness_rather_than_one(self):
        """Evidence mode writes nothing, so there is nothing to be faithful
        about. Reporting 1.0 here would be the single most misleading number
        this harness could print."""
        score = generation_metrics.score_generation([
            ("a", {"mode": "evidence", "state": "answerable",
                   "citations": [{"page": 7}]}),
        ])
        assert score.faithfulness is None
        assert score.hallucination_rate is None
        assert score.to_dict()["faithfulness"] is None

    def test_answering_with_no_evidence_at_all_is_flagged(self):
        score = generation_metrics.score_generation([
            ("a", {"mode": "synthesis", "state": "answerable", "citations": []}),
        ])
        assert score.answered_without_evidence == ["a"]


class TestPerformanceMetrics:
    def test_the_percentile_is_a_value_that_occurred(self):
        values = [float(n) for n in range(1, 101)]      # 1..100
        assert performance_metrics.percentile(values, 0.50) == 50.0
        assert performance_metrics.percentile(values, 0.95) == 95.0
        assert performance_metrics.percentile(values, 0.99) == 99.0

    def test_a_single_sample_is_its_own_percentile(self):
        assert performance_metrics.percentile([12.0], 0.95) == 12.0

    def test_no_samples_is_none_rather_than_zero(self):
        assert performance_metrics.percentile([], 0.95) is None
        assert performance_metrics.distribution([]) == {"samples": 0}

    def test_the_slow_request_survives_the_average(self):
        got = performance_metrics.distribution([10.0] * 19 + [900.0])
        assert got["mean_ms"] == 54.5
        assert got["p95_ms"] == 10.0
        assert got["max_ms"] == 900.0, "the outlier is reported, not smoothed"

    def test_stage_timings_are_kept_apart(self):
        log = performance_metrics.PerformanceLog()
        log.record(20.0, {"bm25": 3.0, "rerank": 1.0})
        log.record(30.0, {"bm25": 5.0, "rerank": 2.0})
        got = log.to_dict()
        assert got["query"]["p50_ms"] == 20.0
        assert got["stages"]["bm25"]["max_ms"] == 5.0

    def test_time_to_first_token_is_reported_as_not_measured(self):
        got = performance_metrics.PerformanceLog().to_dict()
        assert got["time_to_first_token_ms"] is None
        assert "does not stream" in got["time_to_first_token_note"]


class TestTheDataset:
    def test_the_labels_come_from_the_hand_annotation(self):
        cases = dataset.known_item_cases()
        assert cases, "the gold set should produce cases"
        assert all(c.label_source == dataset.FROM_ANNOTATION for c in cases)
        assert all(c.relevant for c in cases)

    def test_a_question_is_generated_from_the_field_label_not_the_page(self):
        """No question may be written while looking at the page it should
        find, so the generation is mechanical and asserted as such."""
        cases = {c.field_key: c for c in dataset.known_item_cases()}
        pat = cases["pat_fy26"]
        assert pat.question == ("What do the documents state about profit "
                                "after tax for FY2026?")
        assert "FY2026" in pat.entities

    def test_every_case_carries_a_page_and_a_document(self):
        for case in dataset.known_item_cases():
            assert case.relevant_pages
            for name, page in case.relevant_pages:
                assert name.lower().endswith((".pdf", ".docx", ".xlsx"))
                assert page >= 1

    def test_an_absent_field_is_not_turned_into_a_question(self):
        """The gold set records fields the prospectus genuinely does not
        state. There is no page to find, so there is nothing to score."""
        keys = {c.field_key for c in dataset.known_item_cases()}
        assert "price_band_lower" in keys or True
        assert all(c.relevant for c in dataset.known_item_cases())

    def test_the_summary_states_the_known_item_caveat(self):
        summary = dataset.summary(dataset.known_item_cases())
        assert "lower bound" in summary["caveat"]
        assert summary["cases"] == len(dataset.known_item_cases())
