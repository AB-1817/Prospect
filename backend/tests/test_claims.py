"""The claim ledger: prose that cannot carry an unsourced number.

The figures in the note were always gate-verified. The narrative sections
were the hole, and this is what closes it. The tests that matter most here
are the adversarial ones: a sentence with a number nobody can source has to
be blocked, however plausible it reads.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend.services import claims
from backend.services.engine import appraisal as ap_mod
from backend.tests.conftest import RUN


@pytest.fixture
def ap(tonbo_full):
    return ap_mod.build(tonbo_full, RUN)


def one(ap, text, evidence, **kw):
    return claims.check(ap, claims.Claim(
        id="C1", section="s", text=text, kind=claims.DRAFTED,
        evidence=list(evidence), **kw))


class TestTheVerifier:
    def test_a_figure_that_matches_its_evidence_is_supported(self, ap):
        claim = one(ap, "Profit after tax was 50.88 crore in FY2026.", ["pat_fy26"])
        assert claim.ok and not claim.unsupported

    def test_an_invented_figure_is_blocked(self, ap):
        """The sentence reads perfectly well. That is the danger."""
        claim = one(ap, "Profit after tax was 61.40 crore in FY2026.", ["pat_fy26"])
        assert not claim.ok
        assert claim.unsupported == ["61.40"]
        assert "not among the figures it cites" in claims.reason(claim)

    def test_a_real_figure_from_the_wrong_field_is_blocked(self, ap):
        """72.757 is a real verified number -- for FY2025, not for this claim."""
        claim = one(ap, "Profit after tax was 72.757 crore in FY2026.", ["pat_fy26"])
        assert not claim.ok and claim.unsupported == ["72.757"]

    def test_citing_the_other_field_supports_it(self, ap):
        claim = one(ap, "Profit after tax was 72.757 crore in FY2025.", ["pat_fy25"])
        assert claim.ok

    def test_a_sentence_citing_nothing_cannot_state_a_figure(self, ap):
        assert not one(ap, "The company earned 500 crore.", []).ok

    def test_a_sentence_with_no_figures_needs_no_evidence(self, ap):
        """Prose is allowed to be prose; it is figures that need sourcing."""
        assert one(ap, "The company designs imaging systems.", []).ok

    def test_a_year_is_not_treated_as_a_claim(self, ap):
        assert one(ap, "The offer opened in 2026 and closed in 2026.", []).ok

    def test_rounding_the_cited_value_is_allowed(self, ap):
        assert one(ap, "Profit after tax was about 50.9 crore.", ["pat_fy26"]).ok
        assert one(ap, "Profit after tax was about 51 crore.", ["pat_fy26"]).ok

    def test_a_share_may_be_written_as_a_percentage(self, ap):
        """0.1858 and 18.58% are the same claim."""
        assert one(ap, "Promoters held 18.58% before the offer.",
                   ["promoter_holding_pre"]).ok

    def test_a_figure_printed_inside_the_evidence_is_sourced_by_it(self, ap):
        """"100% Book Built Offer" is the fact's own wording."""
        claim = one(ap, "The rating is CRISIL BBB+/Stable (Assigned).",
                    ["credit_rating"])
        assert claim.ok

    def test_quoted_text_sources_its_own_figures(self, ap):
        claim = one(ap, "Free float: at least 10 per cent is required.", [],
                    quotes=["at least 10 per cent"])
        assert claim.ok

    def test_the_citation_behind_each_claim_is_recorded(self, ap):
        claim = one(ap, "Profit after tax was 50.88 crore.", ["pat_fy26"])
        assert claim.sources and claim.sources[0]["page"] == 329
        assert claim.sources[0]["quote"]


class TestTheLedger:
    def test_it_writes_what_the_case_supports(self, ap):
        ledger = claims.build(ap)
        assert ledger.to_dict()["supported"] >= 8
        assert not ledger.blocked, [c.text for c in ledger.blocked]
        sections = {c.section for c in ledger.claims}
        assert {"business_overview", "financial_performance",
                "objects_of_the_offer"} <= sections

    def test_every_claim_names_its_evidence_or_quotes_it(self, ap):
        for claim in claims.build(ap).claims:
            if claims._figures(claim.text):
                assert claim.evidence or claim.quotes, claim.text

    def test_a_model_draft_is_held_to_the_same_rule(self, ap):
        """Two sentences: one true to the record, one invented."""
        ledger = claims.build(ap, drafted={"business_overview": (
            "Profit after tax was 50.88 crore in FY2026. "
            "The order book stands at 1,250 crore.")})
        drafted = [c for c in ledger.claims if c.kind == claims.DRAFTED]
        assert len(drafted) == 2
        kept = [c for c in drafted if c.ok]
        assert len(kept) == 1 and "50.88" in kept[0].text
        assert ledger.blocked and "1,250" in ledger.blocked[0].unsupported

    def test_a_blocked_claim_never_reaches_a_section(self, ap):
        ledger = claims.build(ap, drafted={"business_overview":
                                           "Revenue was 9,999 crore."})
        assert all(c.ok for c in ledger.section("business_overview"))

    def test_the_ledger_counts_both_sides(self, ap):
        ledger = claims.build(ap, drafted={"risks": "Debt is 4,321 crore."})
        body = ledger.to_dict()
        assert body["blocked"] == 1
        assert body["supported"] == len(ledger.claims) - 1
        assert body["claims"][0]["id"] == "C001"
