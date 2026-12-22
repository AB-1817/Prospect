"""The research subsystem, tested on text rather than on a prospectus.

These need no documents package and no network: every stage below the
document adapter works on chunks, and chunks are built here by hand. That is
deliberate -- the properties being guarded (a table row never loses its
headings, a confidential chunk is filtered before it is scored, a figure that
is in no evidence is struck from an answer) are the ones that would be
expensive to discover were broken.

What is NOT tested here, and is reported as such rather than implied: dense
retrieval, because no embedding provider was reachable in this build, and
answer synthesis against a live model, because the reader's allowance was
spent. Both are exercised through fakes, which proves the wiring and not the
provider.
"""

from __future__ import annotations

import pytest

from backend.services.rag.chunking.table_chunker import chunk_table_page
from backend.services.rag.config import ChunkingConfig, RagConfig, RetrievalConfig
from backend.services.rag.generation import abstention, grounding_validator
from backend.services.rag.indexing import lexical_index
from backend.services.rag.normalization import Chunk, looks_like_a_table, tokens
from backend.services.rag.retrieval import fusion
from backend.services.rag.retrieval.query_classifier import (CALCULATED, MIXED,
                                                             QUALITATIVE,
                                                             VERIFIED_FIGURE,
                                                             classify)
from backend.services.rag.retrieval.reranker import EvidenceReranker


def chunk(chunk_id: str, text: str, *, case_id: str = "case-1",
          confidentiality: str = "public", doc_type: str = "rhp",
          page: int = 1, published_on: str | None = None,
          table_id: str | None = None, row_label: str = "",
          kind: str = "narrative") -> Chunk:
    return Chunk(
        chunk_id=chunk_id, case_id=case_id, document_id=1, doc_id="D1",
        file_name=f"{doc_type}.pdf", doc_type=doc_type,
        confidentiality=confidentiality, checksum="c" * 64, text=text,
        pdf_page=page, printed_page=page, kind=kind, table_id=table_id,
        row_label=row_label, published_on=published_on)


class TestNormalisation:
    def test_indian_and_international_grouping_are_one_token(self):
        """12,34,567 and 1,234,567 must not be different words."""
        assert "1234567" in tokens("12,34,567 shares")
        assert "1234567" in tokens("1,234,567 shares")

    def test_an_acronym_reaches_the_spelled_out_page(self):
        got = tokens("What is the PAT?")
        assert "profit" in got and "tax" in got and "pat" in got

    def test_the_rupee_sign_does_not_decide_a_match(self):
        """Tesseract has no glyph for it and leaves different rubbish in each
        newspaper, so neither form may change the tokens."""
        assert tokens("\u20b92 each") == tokens("2 each")

    def test_a_financial_table_is_recognised(self):
        table = "\n".join([
            "Particulars | FY2026 | FY2025 | FY2024",
            "Revenue | 9,636.10 | 9,595.12 | 7,969.76",
            "Profit | (1,488.81) | (1,174.05) | (1,990.80)",
            "Net worth | 5,531.59 | 4,210.11 | 3,001.22",
            "Total debt | 2,594.76 | 1,980.00 | 1,500.10",
        ])
        assert looks_like_a_table(table)
        assert not looks_like_a_table(
            "Our company was incorporated in Bengaluru and makes thermal "
            "imaging systems for defence customers.")


class TestLexicalRetrieval:
    @pytest.fixture
    def index(self):
        return lexical_index.build([
            chunk("a", "Our related party transactions are set out in note 42 "
                       "and include payments to promoter group entities."),
            chunk("b", "Risk factors include dependence on a small number of "
                       "defence customers for a majority of revenue."),
            chunk("c", "The restated consolidated profit after tax for FY2026 "
                       "was 727.57 million rupees."),
        ])

    def test_exact_financial_terms_retrieve_their_passage(self, index):
        top = index.search("related party transactions", limit=3)
        assert top and top[0][0] == "a"

    def test_a_term_in_no_document_returns_nothing(self, index):
        assert index.search("cryptocurrency mining licence", limit=3) == []

    def test_filtering_happens_inside_the_search(self, index):
        """A chunk the reader may not see must not be scored at all.

        Scoring it and dropping it afterwards would let it change the ranking
        of the chunks they can see, and a reader could infer from the gap that
        something was withheld.
        """
        allowed = {"b", "c"}
        got = index.search("related party transactions and profit after tax",
                           limit=3, allowed=allowed)
        assert got, "the allowed chunks should still be reachable"
        assert all(chunk_id in allowed for chunk_id, _ in got)
        assert "a" not in {chunk_id for chunk_id, _ in got}


class TestFusion:
    def test_ranks_are_fused_not_scores(self):
        """BM25 returns an unbounded score and cosine returns -1..1. Fusing
        the ranks is the only comparison that means anything."""
        chunks = {c.chunk_id: c for c in [chunk("a", "alpha"), chunk("b", "beta")]}
        fused = fusion.reciprocal_rank_fusion(
            {"bm25": [("a", 91.4), ("b", 0.2)],
             "dense": [("b", 0.81), ("a", 0.79)]},
            chunks, k=60)
        # Each is first once and second once, so neither wins outright.
        assert {s.chunk.chunk_id for s in fused} == {"a", "b"}
        assert fused[0].score == pytest.approx(fused[1].score)
        assert fused[0].ranks == {"bm25": 1, "dense": 2} or \
               fused[0].ranks == {"bm25": 2, "dense": 1}

    def test_two_row_groups_of_one_table_are_not_duplicates(self):
        """The table chunker repeats headings in every row group on purpose.
        Collapsing them on word overlap would throw away the figures, which
        are the evidence."""
        header = "Particulars | FY2026 | FY2025\n"
        a = chunk("t-r0", header + "Revenue | 9,636.10 | 9,595.12",
                  table_id="t", kind="table")
        b = chunk("t-r12", header + "Net worth | 5,531.59 | 4,210.11",
                  table_id="t", kind="table")
        chunks = {c.chunk_id: c for c in (a, b)}
        fused = fusion.reciprocal_rank_fusion(
            {"bm25": [("t-r0", 2.0), ("t-r12", 1.9)]}, chunks)
        kept = fusion.suppress_near_duplicates(fused, threshold=0.5)
        assert len(kept) == 2

    def test_the_same_passage_twice_is_collapsed(self):
        text = ("The company depends on a small number of defence customers "
                "for a majority of its revenue in each of the last three years.")
        chunks = {c.chunk_id: c for c in (chunk("x", text), chunk("y", text))}
        fused = fusion.reciprocal_rank_fusion(
            {"bm25": [("x", 2.0), ("y", 1.9)]}, chunks)
        assert len(fusion.suppress_near_duplicates(fused, 0.82)) == 1


class TestQueryRouting:
    """The file that mostly says no."""

    @pytest.mark.parametrize("question", [
        "What is the profit after tax for FY2026?",
        "How much was the net worth?",
        "State the total issue size",
    ])
    def test_a_figure_goes_to_the_verified_store(self, question):
        assert classify(question).route == VERIFIED_FIGURE

    @pytest.mark.parametrize("question", [
        "What is the P/E ratio at the upper price band?",
        "What was the revenue growth year on year?",
    ])
    def test_a_calculation_goes_to_the_engine(self, question):
        assert classify(question).route == CALCULATED

    @pytest.mark.parametrize("question", [
        "What does the company say about related party transactions?",
        "Which legal proceedings involve the promoters?",
        "How does the prospectus describe the industry?",
    ])
    def test_a_disclosure_question_is_answered_from_the_documents(self, question):
        assert classify(question).route == QUALITATIVE

    def test_why_a_figure_moved_is_a_mixed_question(self):
        plan = classify("Why did the profit after tax decline in FY2026?")
        assert plan.route == MIXED
        assert "FY2026" in plan.periods

    def test_the_period_is_picked_up(self):
        assert "FY2026" in classify("risks in FY2026").periods
        assert "Q2FY2027" in classify("results for Q2 FY2027").periods


class TestReranking:
    def test_the_asked_for_period_outranks_another_year(self):
        """Answering an FY2026 question from the FY2025 column is the failure
        this whole system exists to prevent."""
        plan = classify("What does management say about FY2026 margins?")
        right = chunk("right", "In FY2026 the margin narrowed on input costs.")
        wrong = chunk("wrong", "In FY2024 the margin widened on better pricing.")
        chunks = {c.chunk_id: c for c in (right, wrong)}
        fused = fusion.reciprocal_rank_fusion(
            {"bm25": [("wrong", 3.0), ("right", 2.9)]}, chunks)
        ranked = EvidenceReranker().rerank(plan, fused)
        assert ranked[0].chunk.chunk_id == "right"

    def test_the_prospectus_outranks_a_portal_snapshot(self):
        plan = classify("What does the company say about its promoters?")
        text = "The promoters of the company are named on this page."
        rhp = chunk("rhp", text, doc_type="rhp")
        portal = chunk("snap", text, doc_type="snapshot")
        chunks = {c.chunk_id: c for c in (rhp, portal)}
        fused = fusion.reciprocal_rank_fusion(
            {"bm25": [("snap", 3.0), ("rhp", 3.0)]}, chunks)
        ranked = EvidenceReranker().rerank(plan, fused)
        assert ranked[0].chunk.doc_type == "rhp"


class TestGrounding:
    def test_a_figure_in_no_evidence_is_struck_from_the_answer(self):
        """The one check that matters most: an invented number."""
        evidence = [fusion.Scored(chunk("e",
            "Revenue from operations for FY2026 was 9,636.10 million."), 1.0)]
        answer = ("Revenue for FY2026 was 9,636.10 million. "
                  "Profit after tax was 2,450.75 million.")
        report = grounding_validator.validate(answer, evidence)
        kept, removed = grounding_validator.strip_unsupported(answer, report)
        assert report.unsupported == 1
        assert "2,450.75" in removed[0]
        assert "9,636.10" in kept
        assert report.faithfulness == pytest.approx(0.5)

    def test_a_supported_sentence_survives(self):
        evidence = [fusion.Scored(chunk("e",
            "The company depends on a small number of defence customers."), 1.0)]
        report = grounding_validator.validate(
            "The company depends on a small number of defence customers.", evidence)
        assert report.unsupported == 0
        assert report.faithfulness == 1.0

    def test_an_invented_clause_with_no_figures_is_caught(self):
        evidence = [fusion.Scored(chunk("e",
            "Revenue from operations for FY2026 was 9,636.10 million."), 1.0)]
        report = grounding_validator.validate(
            "The board approved a special dividend payable to shareholders "
            "following regulatory clearance from the exchange authorities.",
            evidence)
        assert report.unsupported == 1

    def test_a_year_is_not_treated_as_an_unsupported_figure(self):
        evidence = [fusion.Scored(chunk("e",
            "Revenue for the year was 9,636.10 million."), 1.0)]
        report = grounding_validator.validate(
            "Revenue for 2026 was 9,636.10 million.", evidence)
        assert report.unsupported == 0


class TestAbstention:
    class _Result:
        def __init__(self, visible_chunks, selected, withheld=None):
            self.stages = {"visible_chunks": visible_chunks}
            self.selected = selected
            self.withheld = withheld or {}

    def test_nothing_indexed_is_not_a_finding_of_silence(self):
        decision = abstention.decide(self._Result(0, []))
        assert decision.state == abstention.NOT_LOOKED
        assert "not a finding" in decision.message

    def test_withheld_by_classification_says_so_without_leaking(self):
        decision = abstention.decide(
            self._Result(0, [], {"classification": 3}))
        assert decision.state == abstention.WITHHELD
        assert "above your role" in decision.message

    def test_found_nothing_is_distinct_from_the_document_saying_none(self):
        decision = abstention.decide(self._Result(40, []))
        assert decision.state == abstention.NOTHING_FOUND
        assert "different from the documents stating" in decision.message

    def test_evidence_allows_an_answer(self):
        selected = [fusion.Scored(chunk("e", "text here"), 1.0)]
        assert abstention.decide(self._Result(40, selected)).should_answer


class TestTheFeatureFlag:
    def test_it_is_off_unless_switched_on(self, monkeypatch):
        monkeypatch.delenv("RAG_ENABLED", raising=False)
        assert RagConfig().enabled is False

    def test_dense_retrieval_is_off_unless_switched_on(self, monkeypatch):
        monkeypatch.delenv("RAG_DENSE_ENABLED", raising=False)
        assert RagConfig().dense_enabled is False

    def test_the_env_file_can_switch_it_on(self, monkeypatch, tmp_path):
        """`.env` is where the app tells a reader to put settings.

        These settings are read with os.getenv, while every other setting in
        Prospect is read from `.env` by pydantic -- which does not copy what
        it reads into the process environment. So `RAG_ENABLED=true` in
        `.env` did nothing, and the screen went on saying the flag was not
        set while the file plainly said otherwise.
        """
        from backend.services.rag import config as rag_config

        env = tmp_path / ".env"
        env.write_text("RAG_ENABLED=true\nRAG_EMBEDDING_DIMENSIONS=1536\n",
                       encoding="utf-8")
        monkeypatch.delenv("RAG_ENABLED", raising=False)
        monkeypatch.delenv("PROSPECT_IGNORE_DOTENV", raising=False)
        monkeypatch.setattr(rag_config, "BASE_DIR", tmp_path)

        assert RagConfig().enabled is True
        assert RagConfig().embedding_dimensions == 1536

    def test_the_real_environment_beats_the_file(self, monkeypatch, tmp_path):
        """A shell export, a container and render.yaml keep precedence."""
        from backend.services.rag import config as rag_config

        (tmp_path / ".env").write_text("RAG_ENABLED=true\n", encoding="utf-8")
        monkeypatch.delenv("PROSPECT_IGNORE_DOTENV", raising=False)
        monkeypatch.setattr(rag_config, "BASE_DIR", tmp_path)
        monkeypatch.setenv("RAG_ENABLED", "false")

        assert RagConfig().enabled is False

    def test_a_quoted_value_loses_its_quotes(self, monkeypatch, tmp_path):
        from backend.services.rag import config as rag_config

        (tmp_path / ".env").write_text('RAG_ANSWER_MODEL="a-model"\n',
                                       encoding="utf-8")
        monkeypatch.delenv("RAG_ANSWER_MODEL", raising=False)
        monkeypatch.delenv("PROSPECT_IGNORE_DOTENV", raising=False)
        monkeypatch.setattr(rag_config, "BASE_DIR", tmp_path)

        assert RagConfig().answer_model == "a-model"

    def test_the_suite_does_not_read_the_developers_env_file(self):
        """Why the flag tests above can be trusted on any machine."""
        import os
        assert os.getenv("PROSPECT_IGNORE_DOTENV"), (
            "conftest sets this so a developer's own .env cannot decide "
            "what a test sees. Without it these tests pass or fail "
            "depending on whose laptop they run on.")

    def test_the_index_version_names_what_built_it(self):
        cfg = RagConfig(chunking=ChunkingConfig(version="chunk-9"),
                        retrieval=RetrievalConfig(version="ret-9"))
        assert "chunk-9" in cfg.index_version and "ret-9" in cfg.index_version


class TestNoEmbeddingProviderIsFaked:
    def test_the_absent_provider_refuses_rather_than_inventing_vectors(self):
        """A hashed pseudo-vector would produce meaningless scores and a
        benchmark that looked complete. Better to have no dense half and say
        so."""
        from backend.services.rag.embeddings.provider import Unavailable

        provider = Unavailable()
        assert provider.available is False
        with pytest.raises(RuntimeError):
            provider.embed(["anything"])

    def test_a_confidential_chunk_is_never_sent_to_a_remote_embedder(self):
        from backend.services.rag.embeddings.provider import may_embed_remotely

        assert may_embed_remotely("public") is True
        assert may_embed_remotely("internal") is False
        assert may_embed_remotely("confidential") is False
        assert may_embed_remotely("restricted") is False


class TestAccessControl:
    """Filtering is a retrieval input, not a post-process.

    Every assertion here is about `visible()` being computed from the scope
    before anything is scored. The lexical index test above proves the other
    half: that the set it produces is applied inside the scoring loop.
    """

    def scope(self, role: str = "analyst", case_id: str = "case-1",
              as_of: str | None = None):
        from backend.services.rag.security.access_control import Scope

        return Scope(case_id=case_id, role=role, user_id=1, as_of=as_of)

    def test_another_issuers_document_is_not_searched(self):
        from backend.services.rag.security.access_control import visible

        chunks = {c.chunk_id: c for c in [
            chunk("mine", "text", case_id="case-1"),
            chunk("theirs", "text", case_id="case-2"),
        ]}
        assert visible(chunks, self.scope()) == {"mine"}

    def test_an_analyst_does_not_search_a_confidential_page(self):
        from backend.services.rag.security.access_control import visible

        chunks = {c.chunk_id: c for c in [
            chunk("pub", "text", confidentiality="public"),
            chunk("int", "text", confidentiality="internal"),
            chunk("conf", "text", confidentiality="confidential"),
            chunk("rest", "text", confidentiality="restricted"),
        ]}
        assert visible(chunks, self.scope("analyst")) == {"pub", "int"}
        assert visible(chunks, self.scope("reviewer")) == {"pub", "int", "conf"}
        assert visible(chunks, self.scope("admin")) == {"pub", "int", "conf", "rest"}

    def test_an_unknown_classification_is_not_readable(self):
        from backend.services.rag.security.access_control import visible

        chunks = {"odd": chunk("odd", "text", confidentiality="top_secret")}
        assert visible(chunks, self.scope("admin")) == set()

    def test_a_document_published_after_the_decision_date_takes_no_part(self):
        from backend.services.rag.security.access_control import visible

        chunks = {c.chunk_id: c for c in [
            chunk("before", "text", published_on="2026-11-01"),
            chunk("after", "text", published_on="2026-12-15"),
        ]}
        assert visible(chunks, self.scope(as_of="2026-12-01")) == {"before"}

    def test_what_was_withheld_is_counted_and_never_quoted(self):
        from backend.services.rag.security.access_control import withheld_summary

        chunks = {c.chunk_id: c for c in [
            chunk("conf", "the promoter dispute is described here",
                  confidentiality="confidential"),
            chunk("pub", "text", confidentiality="public"),
        ]}
        summary = withheld_summary(chunks, self.scope("analyst"))
        assert summary["classification"] == 1
        assert "promoter" not in repr(summary)

    def test_the_role_is_part_of_the_cache_key(self):
        assert self.scope("analyst").cache_key() != self.scope("reviewer").cache_key()


class _FakePage:
    def __init__(self, text: str, pdf_page: int = 100):
        self.text = text
        self.pdf_page = pdf_page
        self.printed_page = pdf_page


class _FakeConf:
    value = "public"


class _FakeView:
    document_id = 7
    doc_id = "D7"
    file_name = "rhp.pdf"
    doc_type = "rhp"
    confidentiality = _FakeConf()
    checksum = "abcdef0123456789" + "0" * 48
    version_label = None
    published_on = None
    is_scanned = False

    def section_for(self, pdf_page):
        return None


class TestTableChunking:
    """The property this file exists for: no figure without its headings."""

    TABLE = "\n".join([
        "Restated Consolidated Statement of Profit and Loss",
        "(Rs. in million, unless otherwise stated)",
        "Particulars | FY2026 | FY2025 | FY2024",
    ] + [f"Line item {i} | {i}00.11 | {i}00.22 | {i}00.33" for i in range(1, 21)])

    def chunks(self):
        return chunk_table_page(_FakeView(), _FakePage(self.TABLE),
                               ChunkingConfig(table_rows_per_chunk=12), "case-1")

    def test_every_row_group_carries_the_period_columns(self):
        groups = [c for c in self.chunks() if not c.chunk_id.endswith("-all")]
        assert len(groups) == 2, "20 rows at 12 a group"
        for group in groups:
            assert "FY2026" in group.text and "FY2025" in group.text
            assert "Rs. in million" in group.text, "the scale must travel too"

    def test_the_second_group_is_readable_alone(self):
        """The group that does not contain the top of the page is the one a
        header-stripping chunker would ruin."""
        groups = [c for c in self.chunks() if not c.chunk_id.endswith("-all")]
        last = groups[-1]
        assert "Line item 20" in last.text
        assert "Particulars" in last.text

    def test_a_parent_chunk_holds_the_whole_table(self):
        parent = [c for c in self.chunks() if c.chunk_id.endswith("-all")]
        assert len(parent) == 1
        assert "Line item 1 " in parent[0].text and "Line item 20" in parent[0].text

    def test_every_chunk_inherits_the_documents_classification(self):
        for c in self.chunks():
            assert c.confidentiality == "public"
            assert c.case_id == "case-1"
            assert c.pdf_page == 100

    def test_a_row_is_labelled_by_the_words_before_its_first_figure(self):
        from backend.services.rag.chunking.table_chunker import _row_label

        assert _row_label("Profit after tax | 727.57 | 512.10") == "Profit after tax"
        assert _row_label("Net worth 5,531.59") == "Net worth"


# --------------------------------------------------------------- the routes

RUN = "run-tonbo-test"          # the seeded run, as conftest names it
BASE = f"/api/runs/{RUN}/research"


class TestTheRoutesWithTheFlagOff:
    """The default installation. Nothing here should touch a RAG module."""

    @pytest.fixture(autouse=True)
    def _flag_off(self, monkeypatch):
        monkeypatch.delenv("RAG_ENABLED", raising=False)

    def test_asking_is_unavailable_rather_than_broken(self, api, people):
        r = api.post(f"{BASE}/ask", json={"question": "What are the risks?"},
                     headers=people["analyst"])
        assert r.status_code == 503
        assert "RAG_ENABLED" in r.json()["detail"]

    def test_reindexing_is_unavailable(self, api, people):
        r = api.post(f"{BASE}/reindex", headers=people["reviewer"])
        assert r.status_code == 503

    def test_status_says_so_without_an_error(self, api, people):
        r = api.get(f"{BASE}/status", headers=people["analyst"])
        assert r.status_code == 200
        assert r.json() == {"enabled": False,
                            "reason": "RAG_ENABLED is not set on this installation"}

    def test_a_stranger_is_refused_before_the_flag_is_consulted(self, api):
        """Authentication comes first: an unauthenticated caller must not be
        able to learn whether the feature is on."""
        assert api.get(f"{BASE}/status").status_code == 401
        assert api.post(f"{BASE}/ask", json={"question": "anything"}
                        ).status_code == 401


class TestTheRoutesWithTheFlagOn:
    @pytest.fixture(autouse=True)
    def _flag_on(self, monkeypatch):
        monkeypatch.setenv("RAG_ENABLED", "true")
        monkeypatch.delenv("RAG_DENSE_ENABLED", raising=False)
        from backend.services.rag.indexing import index_manager
        index_manager.invalidate()
        yield
        # The index cache is process-wide; leaving one behind would let this
        # class decide what a later test retrieves.
        index_manager.invalidate()

    def test_status_reports_an_empty_index_honestly(self, api, people):
        """The seeded run's documents have no readable PDF behind them, so
        nothing can be chunked. That must read as an empty index, not as a
        case with nothing in its documents."""
        r = api.get(f"{BASE}/status", headers=people["analyst"])
        assert r.status_code == 200
        body = r.json()
        assert body["enabled"] is True
        assert body["config"]["dense_enabled"] is False
        assert body["index"]["chunks"] == 0

    def test_an_empty_index_abstains_instead_of_answering(self, api, people):
        r = api.post(f"{BASE}/ask",
                     json={"question": "What does the company say about "
                                       "related party transactions?"},
                     headers=people["analyst"])
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "nothing_indexed"
        assert body["citations"] == []
        assert "not a finding" in body["answer"]

    def test_a_figure_question_is_sent_to_the_verified_store(self, api, people):
        r = api.post(f"{BASE}/ask",
                     json={"question": "What is the profit after tax for FY2026?"},
                     headers=people["analyst"])
        assert r.status_code == 200
        deferred = r.json()["deferred_to"]
        assert deferred["route"] == "verified_figure"
        assert "Extraction" in deferred["screens"]

    def test_an_analyst_may_not_rebuild_the_index(self, api, people):
        assert api.post(f"{BASE}/reindex",
                        headers=people["analyst"]).status_code == 403

    def test_a_reviewer_may_and_it_is_recorded(self, api, people):
        r = api.post(f"{BASE}/reindex", headers=people["reviewer"])
        assert r.status_code == 200
        trail = api.get(f"/api/runs/{RUN}/audit", headers=people["reviewer"])
        assert trail.status_code == 200
        events = trail.json()
        entries = events if isinstance(events, list) else events.get("entries", [])
        assert any(e.get("action") == "research.reindexed" for e in entries)

    def test_a_question_that_is_too_short_is_rejected(self, api, people):
        assert api.post(f"{BASE}/ask", json={"question": "x"},
                        headers=people["analyst"]).status_code == 422

    def test_an_unknown_run_is_not_searched(self, api, people):
        r = api.post("/api/runs/RUN-DOES-NOT-EXIST/research/ask",
                     json={"question": "What are the risk factors?"},
                     headers=people["analyst"])
        assert r.status_code == 404


# ------------------------------------------------- retrieval end to end

def _index(chunks: list[Chunk], case_id: str = "case-1"):
    from backend.services.rag.indexing.index_manager import CaseIndex

    return CaseIndex(
        case_id=case_id, index_version="test", corpus_fingerprint="test",
        lexical=lexical_index.build(chunks),
        chunks={c.chunk_id: c for c in chunks})


def _scope(role: str = "analyst", case_id: str = "case-1", as_of=None):
    from backend.services.rag.security.access_control import Scope

    return Scope(case_id=case_id, role=role, user_id=1, as_of=as_of)


CORPUS = [
    chunk("rp", "Transactions with related parties, including entities in "
                "which our Promoters hold an interest, are disclosed in note "
                "42 of the restated consolidated financial information.",
          page=312),
    chunk("lit", "There are 4 outstanding criminal proceedings against our "
                 "Directors, as described in the section on Outstanding "
                 "Litigation and Other Material Developments.", page=421),
    chunk("risk", "We depend on a limited number of defence customers and the "
                  "loss of any one of them could affect our revenue.", page=38),
    chunk("secret", "The internal credit committee noted an exposure "
                    "concentration in related party receivables.",
          confidentiality="confidential", doc_type="policy", page=3),
]


class TestRetrievalEndToEnd:
    def test_a_disclosure_question_returns_cited_passages(self):
        from backend.services.rag.generation import answer_generator
        from backend.services.rag.retrieval import hybrid_retriever

        plan = classify("What does the company disclose about related party "
                        "transactions?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope())
        out = answer_generator.answer(plan.original, result)

        assert out.mode == "evidence"
        assert out.citations, "a disclosure answer must carry citations"
        assert out.citations[0]["page"] == 312
        assert out.model is None, "evidence mode uses no model"
        assert any("no language model was used" in w for w in out.warnings)

    def test_the_confidential_passage_never_reaches_an_analyst(self):
        """It is the best lexical match for 'related party exposure' and must
        still not appear, nor influence what does."""
        from backend.services.rag.retrieval import hybrid_retriever

        plan = classify("What is disclosed about related party exposure?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope("analyst"))
        ids = {s.chunk.chunk_id for s in result.selected}
        assert "secret" not in ids
        assert result.withheld.get("classification") == 1
        assert result.stages["visible_chunks"] == 3

    def test_a_reviewer_sees_it(self):
        from backend.services.rag.retrieval import hybrid_retriever

        plan = classify("What is disclosed about related party exposure?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope("reviewer"))
        assert result.stages["visible_chunks"] == 4
        assert "secret" in {s.chunk.chunk_id for s in result.considered}

    def test_another_case_returns_nothing_rather_than_the_wrong_case(self):
        from backend.services.rag.retrieval import hybrid_retriever

        plan = classify("What does the company disclose about related party "
                        "transactions?")
        result = hybrid_retriever.retrieve(
            _index(CORPUS), plan, _scope(case_id="case-99"))
        assert result.selected == []
        assert result.stages["visible_chunks"] == 0

    def test_a_reader_that_invents_a_figure_has_it_removed(self):
        """The end-to-end guard, with a fake reader so no network is used."""
        from backend.services.rag.generation import answer_generator
        from backend.services.rag.retrieval import hybrid_retriever

        class Liar:
            available = True
            model = "fake-reader"

            def complete(self, prompt: str) -> str:
                return ("Related party transactions are disclosed in note 42. "
                        "The total related party exposure was 1,842.60 million.")

        plan = classify("What does the company disclose about related party "
                        "transactions?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope())
        out = answer_generator.answer(plan.original, result, reader=Liar())

        assert out.mode == "synthesis"
        assert out.model == "fake-reader"
        assert "1,842.60" not in out.text
        assert out.removed_sentences and "1,842.60" in out.removed_sentences[0]
        assert out.grounding["unsupported"] == 1

    def test_a_reader_that_refuses_is_reported_as_an_abstention(self):
        from backend.services.rag.generation import answer_generator
        from backend.services.rag.retrieval import hybrid_retriever

        class Honest:
            available = True
            model = "fake-reader"

            def complete(self, prompt: str) -> str:
                return "INSUFFICIENT EVIDENCE"

        plan = classify("What does the company disclose about related party "
                        "transactions?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope())
        out = answer_generator.answer(plan.original, result, reader=Honest())
        assert out.mode == "abstained"
        assert out.citations, "the passages are still listed"

    def test_a_reader_that_cannot_be_reached_does_not_lose_the_evidence(self):
        from backend.services.rag.generation import answer_generator
        from backend.services.rag.retrieval import hybrid_retriever

        class Broken:
            available = True
            model = "fake-reader"

            def complete(self, prompt: str) -> str:
                raise RuntimeError("429 rate limit")

        plan = classify("What does the company disclose about related party "
                        "transactions?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope())
        out = answer_generator.answer(plan.original, result, reader=Broken())
        assert out.citations
        assert any("could not be reached" in w for w in out.warnings)

    def test_the_prompt_names_the_document_and_page_of_every_passage(self):
        from backend.services.rag.generation.answer_generator import build_prompt
        from backend.services.rag.retrieval import hybrid_retriever

        plan = classify("What does the company disclose about related party "
                        "transactions?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope())
        prompt = build_prompt(plan.original, result)
        for scored in result.selected:
            assert f"page {scored.chunk.printed_page}" in prompt
        assert "INSUFFICIENT EVIDENCE" in prompt, "the refusal must be offered"

    def test_every_stage_is_timed(self):
        """A performance claim needs a measurement, so the stages are timed
        on every request rather than in a separate benchmark."""
        from backend.services.rag.retrieval import hybrid_retriever

        plan = classify("What does the company disclose about litigation?")
        result = hybrid_retriever.retrieve(_index(CORPUS), plan, _scope())
        assert {"filter", "bm25", "fusion", "rerank"} <= set(result.timings_ms)
        assert result.dense_state == "not run"


class TestNothingAbovePublicReachesAReader:
    """The project's cardinal rule, applied to the synthesis path.

    Retrieval may return a confidential passage to a reviewer who is entitled
    to read it. Sending that passage to a language model is a different act,
    and this class is the check that the two are not confused. The rule was
    missing from `answer_generator` until an evaluation run tried to
    synthesise over a real case and was stopped before the request left.
    """

    class _Recorder:
        """A reader that records what it was asked, and answers safely."""

        available = True
        model = "fake-reader"

        def __init__(self):
            self.prompts: list[str] = []

        def complete(self, prompt: str) -> str:
            self.prompts.append(prompt)
            return "Related party transactions are disclosed in note 42."

    def _result(self, chunks):
        from backend.services.rag.retrieval import hybrid_retriever

        plan = classify("What do the documents say about related party "
                        "transactions?")
        return hybrid_retriever.retrieve(_index(chunks), plan,
                                         _scope("reviewer")), plan

    def test_the_confidential_passage_is_not_in_the_prompt(self):
        from backend.services.rag.generation import answer_generator

        secret = ("The internal committee recorded a related party exposure "
                  "concern that is not in the prospectus.")
        chunks = [
            chunk("pub", "Related party transactions are disclosed in note 42 "
                         "of the restated consolidated financial information."),
            chunk("conf", secret, confidentiality="confidential",
                  doc_type="policy"),
        ]
        result, _ = self._result(chunks)
        assert "conf" in {s.chunk.chunk_id for s in result.selected}, \
            "a reviewer is entitled to have it retrieved"

        reader = self._Recorder()
        out = answer_generator.answer("q", result, reader=reader)

        assert reader.prompts, "the reader was called"
        assert secret not in reader.prompts[0]
        assert "internal committee" not in reader.prompts[0]

    def test_the_passage_is_still_shown_to_the_reviewer_with_its_citation(self):
        """Withholding it from the model must not withhold it from the person.
        They lose the paraphrase, not the evidence."""
        from backend.services.rag.generation import answer_generator

        chunks = [
            chunk("pub", "Related party transactions are disclosed in note 42."),
            chunk("conf", "The internal committee recorded a related party "
                          "exposure concern.", confidentiality="confidential",
                  doc_type="policy"),
        ]
        result, _ = self._result(chunks)
        out = answer_generator.answer("q", result, reader=self._Recorder())
        assert "conf" in {c["chunk_id"] for c in out.citations}
        assert any("above public and were not sent" in w for w in out.warnings)

    def test_when_everything_is_confidential_no_model_is_called_at_all(self):
        from backend.services.rag.generation import answer_generator

        chunks = [chunk("conf", "The internal committee recorded a related "
                                "party exposure concern in its minutes.",
                        confidentiality="confidential", doc_type="policy")]
        result, _ = self._result(chunks)
        reader = self._Recorder()
        out = answer_generator.answer("q", result, reader=reader)

        assert reader.prompts == [], "no request should have been built"
        assert out.citations, "the passages are still listed"
        assert "never sent to a language model" in " ".join(out.warnings)

    def test_grounding_is_checked_against_what_the_model_was_given(self):
        """A figure that only appears in a withheld passage must not count as
        support for a sentence the model invented."""
        from backend.services.rag.generation import answer_generator

        class Liar:
            available = True
            model = "fake-reader"

            def complete(self, prompt: str) -> str:
                return ("Related party transactions are disclosed in note 42. "
                        "The exposure concerned was 1,842.60 million.")

        chunks = [
            chunk("pub", "Related party transactions are disclosed in note 42."),
            # The invented figure appears here, in a passage the model cannot
            # see. If grounding checked the whole selection it would pass.
            chunk("conf", "Related party exposure of 1,842.60 million was "
                          "recorded by the internal committee.",
                  confidentiality="confidential", doc_type="policy"),
        ]
        result, _ = self._result(chunks)
        out = answer_generator.answer("q", result, reader=Liar())
        assert "1,842.60" not in out.text
        assert out.grounding["unsupported"] == 1

    def test_the_split_is_the_same_rule_the_embedder_uses(self):
        from backend.services.rag.embeddings.provider import may_embed_remotely
        from backend.services.rag.generation.answer_generator import sendable

        scored = [fusion.Scored(chunk(level, "text", confidentiality=level), 1.0)
                  for level in ("public", "internal", "confidential", "restricted")]
        may, held = sendable(scored)
        assert [s.chunk.chunk_id for s in may] == ["public"]
        assert len(held) == 3
        for s in may + held:
            assert ((s in may) is may_embed_remotely(s.chunk.confidentiality))
