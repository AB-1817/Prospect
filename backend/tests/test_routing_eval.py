"""Measuring the router on its own.

Coverage can fail in three places and they need different work. This
measure isolates the first: whether the page holding the answer is among
the pages the model is shown, and how highly it is ranked.
"""

from __future__ import annotations

import pytest

from backend.services.extractor import routing_eval as re_


def placed(**kw):
    base = dict(key="k", document="d.pdf", wanted_page=10, rank=1, routed=[10])
    return re_.Placement(**{**base, **kw})


class TestTheArithmetic:
    def test_rank_is_one_based_and_none_when_absent(self):
        assert re_.rank_of(329, [23, 329, 331]) == 2
        assert re_.rank_of(329, [23, 331]) is None

    def test_hit_at_k_counts_only_within_the_depth(self):
        rows = [placed(rank=1), placed(rank=3), placed(rank=7), placed(rank=None)]
        m = re_.measure(rows)
        assert m["fields"] == 4
        assert m["hit@1"] == 0.25
        assert m["hit@3"] == 0.5
        assert m["hit@6"] == 0.5
        assert m["hit@10"] == 0.75

    def test_mrr_rewards_a_higher_rank(self):
        assert re_.measure([placed(rank=1)])["mrr"] == 1.0
        assert re_.measure([placed(rank=2)])["mrr"] == 0.5
        assert re_.measure([placed(rank=1), placed(rank=3)])["mrr"] == round(
            (1 + 1 / 3) / 2, 3)

    def test_a_page_never_routed_scores_zero_rather_than_being_skipped(self):
        """Dropping it from the denominator would flatter the router."""
        m = re_.measure([placed(rank=1), placed(rank=None, key="lost")])
        assert m["hit@10"] == 0.5 and m["mrr"] == 0.5
        assert m["never_routed"] == ["lost"]

    def test_a_field_with_no_annotated_page_is_not_measured(self):
        assert re_.measure([placed(wanted_page=0)])["fields"] == 0

    def test_each_document_is_reported_on_its_own(self):
        """One awkward layout must not hide inside an average."""
        rows = [placed(document="a.pdf", rank=1), placed(document="b.pdf", rank=4)]
        by = re_.by_document(rows)
        assert by["a.pdf"]["hit@1"] == 1.0
        assert by["b.pdf"]["hit@1"] == 0.0


class TestAgainstTheRealDocuments:
    @pytest.fixture(scope="class")
    def result(self, request):
        from backend.config import settings

        if not any(settings.sources_dir.rglob("*.pdf")):
            pytest.skip("the supplied case documents are not on this machine")
        return re_.run()

    def test_every_answer_page_is_among_the_pages_the_model_is_shown(self, result):
        """A field is routed six pages. The answer has to be in them.

        This is the regression guard for the router: if a change to the
        section map or the keywords starts hiding an answer page, coverage
        falls and this says so before anyone spends a day blaming the model.
        """
        overall = result["overall"]
        assert overall["hit@6"] == 1.0, overall["never_routed"]

    def test_the_answer_page_is_usually_ranked_first(self, result):
        assert result["overall"]["mrr"] >= 0.8

    def test_every_document_is_measured_separately(self, result):
        assert len(result["by_document"]) >= 4
